"""The Guardian engine: ``authorize`` -> ``record`` -> undo, plus panic."""

from __future__ import annotations

import itertools
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

from kairo.assistant.contracts import (
    UNDO_ARG,
    Action,
    ActionResult,
    Decision,
    PolicyDecision,
    RiskLevel,
    default_risk,
)
from kairo.guardian.analysis import Analyzer, Assessment
from kairo.guardian.audit import AuditLog, ChainStatus
from kairo.guardian.journal import DEFAULT_MAX_ENTRIES, UndoJournal
from kairo.guardian.panic import PanicCallback, PanicSwitch
from kairo.guardian.policy import decide, is_owner_unlock
from kairo.guardian.redact import redact_text, redact_value
from kairo.guardian.rules import RulesError, RuleSet, load_rules
from kairo.guardian.winpaths import PathContext

logger = logging.getLogger(__name__)


class Guardian:
    """Implements :class:`kairo.assistant.interfaces.GuardianEngine`."""

    def __init__(
        self,
        *,
        ctx: PathContext,
        audit: AuditLog,
        journal: UndoJournal,
        rules_path: str | Path | None = None,
        strict_remote: bool = True,
        mass_threshold: int = 25,
        rules_check_interval: float = 1.0,
    ) -> None:
        self.ctx = ctx
        self.audit = audit
        self.journal = journal
        self.strict_remote = strict_remote
        self.analyzer = Analyzer(ctx, mass_threshold=mass_threshold)
        self.rules_path = Path(rules_path) if rules_path is not None else None
        self.rules_error = ""
        self.audit_errors = 0
        self._panic = PanicSwitch()
        self._rules = RuleSet()
        self._rules_mtime: float | None = None
        self._rules_checked = 0.0
        self._rules_interval = rules_check_interval
        if self.rules_path is not None:
            self.reload_rules()

    # -- rules ---------------------------------------------------------------
    @property
    def rules(self) -> RuleSet:
        return self._rules

    def reload_rules(self) -> RuleSet:
        """Re-read the rules file. Raises :class:`RulesError` if it is invalid
        (the previous rules stay active)."""
        if self.rules_path is None:
            return self._rules
        try:
            mtime = self.rules_path.stat().st_mtime
        except OSError:
            mtime = None
        try:
            rules = load_rules(self.rules_path, self.ctx)
        except RulesError as exc:
            self.rules_error = str(exc)
            self._rules_mtime = mtime
            raise
        self._rules, self._rules_mtime, self.rules_error = rules, mtime, ""
        for warning in rules.warnings:
            logger.warning("guardian rules: %s", warning)
        return rules

    def _maybe_reload(self) -> None:
        now = time.monotonic()
        if self.rules_path is None or now - self._rules_checked < self._rules_interval:
            return
        self._rules_checked = now
        try:
            mtime: float | None = self.rules_path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime != self._rules_mtime:
            try:
                self.reload_rules()
            except RulesError as exc:
                logger.error("guardian rules not reloaded: %s", exc)

    # -- decisions -------------------------------------------------------------
    def assess(self, action: Action) -> Assessment:
        """Static risk analysis (exposed for the dashboard and tests)."""
        return self.analyzer.assess(action)

    def authorize(self, action: Action) -> PolicyDecision:
        """Pure, fast decision. Fails closed: an internal error blocks."""
        try:
            self._maybe_reload()
            assessment = self.analyzer.assess(action)
            return decide(
                action,
                assessment,
                self._rules,
                strict_remote=self.strict_remote,
                halted=self._panic.is_halted,
            )
        except Exception:  # noqa: BLE001 - never let a bad action crash the caller
            logger.exception(
                "guardian failed to judge %r", getattr(action, "tool", "?")
            )
            level = RiskLevel.L3
            try:
                level = max(default_risk(str(action.tool)), RiskLevel.L2)
            except Exception:  # noqa: BLE001
                pass
            return PolicyDecision(
                Decision.BLOCK, level, "internal error while checking"
            )

    # -- audit and undo ------------------------------------------------------
    def record(
        self, action: Action, decision: PolicyDecision, result: ActionResult | None
    ) -> None:
        """Append to the audit log and update the undo journal."""
        fields: dict[str, Any] = {
            "tool": action.tool,
            "args": redact_value(action.args),
            "origin": getattr(action.origin, "value", str(action.origin)),
            "tainted": action.tainted,
            "speaker_verified": action.speaker_verified,
            "request_id": action.request_id,
            "action_id": action.action_id,
            "decision": decision.decision.value,
            "level": int(decision.level),
            "reason": redact_text(decision.reason),
            "rule_id": decision.rule_id,
            "owner_unlock": is_owner_unlock(decision),
        }
        if result is not None:
            fields["result"] = {
                "ok": result.ok,
                "message": redact_text(result.message),
                "error": redact_text(result.error),
                "verified": result.verified,
                "elapsed_ms": round(float(result.elapsed_ms), 3),
                "undoable": result.undo is not None,
            }
        self._audit("action", fields)
        if result is None or not result.ok or decision.decision is Decision.BLOCK:
            return
        if isinstance(action.args, dict) and UNDO_ARG in action.args:
            self.journal.pop_matching(action.tool, action.args[UNDO_ARG])
        elif result.undo is not None:
            self.journal.push(action, result)

    def _audit(self, event: str, fields: dict[str, Any]) -> None:
        try:
            self.audit.append(event, **fields)
        except Exception:  # noqa: BLE001 - auditing must not crash the executor
            self.audit_errors += 1
            logger.exception("guardian audit write failed")

    def last_undoable(self) -> Optional[tuple[Action, ActionResult]]:
        return self.journal.last_undoable()

    def mark_undone(self, action_id: str) -> bool:
        """Called by the executor after a successful undo; the action is removed
        from the journal so the next "undo that" walks further back."""
        return self.journal.mark_undone(str(action_id))

    def pop_undo(self) -> Optional[tuple[Action, ActionResult]]:
        """Drop the newest undo entry (e.g. after an undo outside ``record``)."""
        return self.journal.pop()

    def verify_audit(self) -> ChainStatus:
        return self.audit.verify_chain()

    # -- panic -----------------------------------------------------------------
    def panic(self) -> None:
        failed = self._panic.panic()
        self._audit("panic", {"callback_failures": failed})

    def resume(self) -> None:
        self._panic.resume()
        self._audit("resume", {})

    @property
    def is_halted(self) -> bool:
        return self._panic.is_halted

    def on_panic(self, callback: PanicCallback) -> Callable[[], None]:
        """Run *callback* on every panic. Returns an unregister function."""
        return self._panic.on_panic(callback)


def build_guardian(
    *,
    rules_path: str | Path | None = None,
    audit_path: str | Path | None = None,
    journal_path: str | Path | None = None,
    strict_remote: bool = True,
    fake: bool = False,
    home: str | None = None,
    mass_threshold: int = 25,
    audit_max_bytes: int = 10 * 1024 * 1024,
    journal_max_entries: int = DEFAULT_MAX_ENTRIES,
) -> Guardian:
    """Build the Guardian.

    ``fake=True`` gives a deterministic, side-effect-free instance: the
    canonical Windows layout (``C:\\Users\\owner``), in-memory audit log and
    undo journal unless paths are given, and a counter clock. Otherwise the
    audit log and journal default to ``<kairo config dir>/guardian/``.
    ``rules_path`` may be a rules TOML or ``kairo.toml`` (``[[guardian.rules]]``);
    an invalid file raises :class:`RulesError`.
    """
    ctx = PathContext.build(home=home, fake=fake)
    if fake:
        ticks = itertools.count(1)
        clock: Callable[[], float] = lambda: float(next(ticks))  # noqa: E731
        audit = AuditLog(audit_path, max_bytes=audit_max_bytes, clock=clock)
        journal = UndoJournal(
            journal_path, max_entries=journal_max_entries, clock=clock
        )
    else:
        base = _default_dir()
        audit = AuditLog(audit_path or base / "audit.jsonl", max_bytes=audit_max_bytes)
        journal = UndoJournal(
            journal_path or base / "undo.json", max_entries=journal_max_entries
        )
    _warm()
    return Guardian(
        ctx=ctx,
        audit=audit,
        journal=journal,
        rules_path=rules_path,
        strict_remote=strict_remote,
        mass_threshold=mass_threshold,
    )


def _default_dir() -> Path:
    from kairo.core.config import DEFAULT_CONFIG_DIR

    path = Path(
        os.environ.get("KAIRO_GUARDIAN_DIR", "") or DEFAULT_CONFIG_DIR / "guardian"
    )
    path.mkdir(parents=True, exist_ok=True)
    return path


def _warm() -> None:
    """Load lazy dependencies now so the first ``authorize`` is fast."""
    from kairo.guardian import redact
    from kairo.guardian.winpaths import _sensitive_patterns

    redact.warm()
    _sensitive_patterns()


__all__ = ["Guardian", "build_guardian"]

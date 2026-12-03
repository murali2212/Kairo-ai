"""The executor: the only path from an :class:`Action` to a side effect.

Pipeline for every action (spec 4 rule 3, 6.10):

1. resolve the tool (unknown tools are refused) and validate its arguments;
2. refuse if Guardian is halted (panic);
3. ``guardian.authorize`` -> ALLOW / CONFIRM (ask via the broker) / BLOCK;
4. publish ``action.start``, run the provider with a timeout, publish
   ``action.end``;
5. ``guardian.record`` the decision and result (audit + undo journal).

Built-in tools (``assistant.cancel``, ``assistant.undo``, ``ui.open_dashboard``)
are implemented here but still pass through Guardian.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Sequence

from kairo.assistant.bus import EventBus
from kairo.assistant.confirm import ConfirmationBroker, Outcome
from kairo.assistant.contracts import (
    UNDO_ARG,
    Action,
    ActionResult,
    Decision,
    Origin,
    PolicyDecision,
    RiskLevel,
    Topic,
    now_ms,
)
from kairo.assistant.interfaces import GuardianEngine
from kairo.assistant.observability import redact, redact_args
from kairo.assistant.tools import (
    BUILTIN_TOOLS,
    ArgumentError,
    ToolRegistry,
    validate_args,
    validate_extension_args,
)

logger = logging.getLogger(__name__)

DEFAULT_TOOL_TIMEOUT_S = 20.0
TOOL_TIMEOUTS_S: Mapping[str, float] = {
    "web.search": 30.0,
    "files.search": 30.0,
    "shell.run": 120.0,
    "extend.inspect_repo": 120.0,
    "extend.install_repo": 600.0,
    "screen.capture": 10.0,
    "screen.ocr": 15.0,
}
"""Per-tool execution timeouts. The spec gives no number, so the default is a
generous 20 s for desktop actions with longer budgets for I/O-heavy tools."""

ConfirmHook = Callable[[bool], None]
current_confirm_hook: contextvars.ContextVar[ConfirmHook | None] = (
    contextvars.ContextVar("kairo_confirm_hook", default=None)
)
"""Set by the task board so a background task shows ``needs_you`` while waiting."""


@dataclass(slots=True)
class ExecutorHooks:
    """Callbacks the turn manager installs for built-in tools."""

    cancel: Callable[[], Awaitable[None] | None] | None = None


@dataclass(slots=True)
class ExecutorStats:
    executed: int = 0
    refused: int = 0
    blocked: int = 0
    denied: int = 0
    failed: int = 0
    timeouts: int = 0
    last_overhead_ms: float = 0.0

    def snapshot(self) -> dict[str, Any]:
        return {
            "executed": self.executed,
            "refused": self.refused,
            "blocked": self.blocked,
            "denied": self.denied,
            "failed": self.failed,
            "timeouts": self.timeouts,
            "last_overhead_ms": round(self.last_overhead_ms, 3),
        }


def _fail(error: str, message: str, started: float) -> ActionResult:
    return ActionResult(
        ok=False, message=message, error=error, elapsed_ms=now_ms() - started
    )


class Executor:
    """Validates, authorizes, runs, records (see module docstring)."""

    def __init__(
        self,
        *,
        bus: EventBus,
        guardian: GuardianEngine,
        registry: ToolRegistry,
        broker: ConfirmationBroker,
        default_timeout_s: float = DEFAULT_TOOL_TIMEOUT_S,
        timeouts_s: Mapping[str, float] | None = None,
    ) -> None:
        self.bus = bus
        self.guardian = guardian
        self.registry = registry
        self.broker = broker
        self.hooks = ExecutorHooks()
        self.stats = ExecutorStats()
        self._default_timeout = default_timeout_s
        self._timeouts = dict(TOOL_TIMEOUTS_S)
        if timeouts_s:
            self._timeouts.update(timeouts_s)
        self._undone: set[str] = set()

    def timeout_for(self, tool: str) -> float:
        return self._timeouts.get(tool, self._default_timeout)

    # ------------------------------------------------------------------
    async def execute(self, action: Action) -> ActionResult:
        """Run one action through the full pipeline. Never raises (except cancel)."""
        started = now_ms()
        spec = self.registry.spec_for(action.tool)
        if spec is None or action.tool not in self.registry:
            self.stats.refused += 1
            logger.info("refused unknown tool %s", action.tool)
            return _fail(
                "unknown_tool", f"I don't have a tool called {action.tool}.", started
            )
        try:
            if self.registry.is_extension(action.tool):
                action.args = validate_extension_args(spec, action.args)
            else:
                action.args = validate_args(spec, action.args)
        except ArgumentError as exc:
            self.stats.refused += 1
            return _fail("bad_args", str(exc), started)

        if action.tool != "assistant.cancel" and self._halted():
            self.stats.refused += 1
            return _fail(
                "halted",
                "I'm stopped after the panic key. Say 'resume' first.",
                started,
            )

        decision = self._authorize(action)
        if decision.decision == Decision.BLOCK:
            self.stats.blocked += 1
            reason = decision.reason or "that action is not allowed"
            self.bus.publish(Topic.BLOCKED, {"tool": action.tool, "reason": reason})
            self._record(action, decision, None)
            return _fail("blocked", f"I can't do that: {reason}.", started)

        if decision.decision == Decision.CONFIRM:
            outcome = await self._confirm(action, decision)
            if not outcome.approved:
                self.stats.denied += 1
                self._record(action, decision, None)
                message = {
                    Outcome.TIMEOUT: "No answer, so I didn't do it.",
                    Outcome.CANCELLED: "Cancelled.",
                }.get(outcome, "Okay, I won't.")
                return _fail(outcome.value, message, started)
            if self._halted():  # panic while the card was showing
                self.stats.refused += 1
                return _fail("halted", "I'm stopped.", started)

        self.stats.last_overhead_ms = now_ms() - started
        result = await self._run(action, started)
        self._record(action, decision, result)
        return result

    async def execute_many(self, actions: Sequence[Action]) -> list[ActionResult]:
        """Run actions in order, stopping at the first failure.

        Consecutive read-only (L0) actions that do not read screen context are
        independent and run concurrently.
        """
        results: list[ActionResult] = []
        i = 0
        while i < len(actions):
            batch = [actions[i]]
            if self._independent(actions[i]):
                j = i + 1
                while j < len(actions) and self._independent(actions[j]):
                    batch.append(actions[j])
                    j += 1
            if len(batch) == 1:
                out = [await self.execute(batch[0])]
            else:
                out = list(await asyncio.gather(*(self.execute(a) for a in batch)))
            results.extend(out)
            if not all(r.ok for r in out):
                break
            i += len(batch)
        return results

    def _independent(self, action: Action) -> bool:
        spec = self.registry.spec_for(action.tool)
        return (
            spec is not None
            and spec.risk == RiskLevel.L0
            and not spec.reads_context
            and action.tool not in BUILTIN_TOOLS
        )

    # ------------------------------------------------------------------
    def _halted(self) -> bool:
        try:
            return bool(self.guardian.is_halted)
        except Exception:
            logger.exception("guardian.is_halted failed; treating as halted")
            return True

    def _authorize(self, action: Action) -> PolicyDecision:
        try:
            return self.guardian.authorize(action)
        except Exception as exc:  # fail closed
            logger.exception("guardian.authorize failed for %s", action.tool)
            return PolicyDecision(
                Decision.BLOCK,
                RiskLevel.L3,
                f"safety check failed ({type(exc).__name__})",
                "guardian_error",
            )

    def _record(
        self, action: Action, decision: PolicyDecision, result: ActionResult | None
    ) -> None:
        try:
            self.guardian.record(action, decision, result)
        except Exception:
            logger.exception("guardian.record failed for %s", action.tool)

    async def _confirm(self, action: Action, decision: PolicyDecision) -> Outcome:
        hook = current_confirm_hook.get()
        if hook is not None:
            hook(True)
        try:
            return await self.broker.request(action, decision)
        finally:
            if hook is not None:
                hook(False)

    async def _run(self, action: Action, started: float) -> ActionResult:
        self.bus.publish(
            Topic.ACTION_START,
            {
                "action_id": action.action_id,
                "tool": action.tool,
                "args": redact_args(action.args),
            },
        )
        try:
            if action.tool in BUILTIN_TOOLS:
                result = await self._builtin(action)
            else:
                provider = self.registry.provider_for(action.tool)
                assert provider is not None  # checked by ``in registry``
                result = await asyncio.wait_for(
                    provider.run(action), self.timeout_for(action.tool)
                )
                if not isinstance(result, ActionResult):
                    raise TypeError(f"provider returned {type(result).__name__}")
        except asyncio.TimeoutError:
            self.stats.timeouts += 1
            result = ActionResult(
                ok=False,
                message=f"{action.tool} took too long, so I stopped it.",
                error="timeout",
            )
        except asyncio.CancelledError:
            self.bus.publish(
                Topic.ACTION_END,
                {
                    "action_id": action.action_id,
                    "tool": action.tool,
                    "args": redact_args(action.args),
                    "ok": False,
                    "message": "Cancelled.",
                },
            )
            raise
        except Exception as exc:
            logger.exception("tool %s failed", action.tool)
            result = ActionResult(
                ok=False,
                message=f"Something went wrong running {action.tool}.",
                error=redact(f"{type(exc).__name__}: {exc}"),
            )
        result.elapsed_ms = result.elapsed_ms or (now_ms() - started)
        self.stats.executed += 1
        if not result.ok:
            self.stats.failed += 1
        self.bus.publish(
            Topic.ACTION_END,
            {
                "action_id": action.action_id,
                "tool": action.tool,
                "args": redact_args(action.args),
                "ok": result.ok,
                "message": result.message,
            },
        )
        return result

    # ------------------------------------------------------------------
    async def _builtin(self, action: Action) -> ActionResult:
        if action.tool == "ui.open_dashboard":
            self.bus.publish(Topic.OPEN_DASHBOARD, {})
            return ActionResult(ok=True, message="Opening the dashboard.")
        if action.tool == "assistant.cancel":
            if self.hooks.cancel is not None:
                out = self.hooks.cancel()
                if out is not None:
                    await out
            return ActionResult(ok=True, message="Stopped.")
        return await self._undo(action)

    async def _undo(self, action: Action) -> ActionResult:
        try:
            last = self.guardian.last_undoable()
        except Exception:
            logger.exception("guardian.last_undoable failed")
            last = None
        if last is None or last[0].action_id in self._undone:
            return ActionResult(ok=False, message="There's nothing to undo.", error="")
        original, result = last
        token = result.undo
        provider = self.registry.provider_for(token.tool) if token else None
        if token is None or provider is None:
            return ActionResult(
                ok=False, message="I can't undo that one.", error="no_undo_provider"
            )
        reverse = Action(
            tool=token.tool,
            args={UNDO_ARG: token.data},
            origin=action.origin,
            speaker_verified=action.speaker_verified,
            request_id=action.request_id,
        )
        spec = self.registry.spec_for(original.tool)
        owner_asked = action.origin is Origin.TEXT or (
            action.origin is Origin.VOICE and action.speaker_verified
        )
        if not owner_asked and spec is not None and spec.risk >= RiskLevel.L2:
            # The model, a remote request or an unverified voice asked to reverse
            # a consequential action (re-install a removed extension, ...): that
            # needs the owner's own yes, like the forward action did.
            what = token.description or original.tool
            ask = PolicyDecision(
                Decision.CONFIRM,
                RiskLevel.L2,
                "undoing a consequential action",
                "undo",
                f"Undo this: {what}?",
            )
            outcome = await self._confirm(reverse, ask)
            if not outcome.approved:
                self.stats.denied += 1
                return ActionResult(
                    ok=False, message="Okay, I won't undo it.", error=outcome.value
                )
        try:
            out = await asyncio.wait_for(
                provider.run(reverse), self.timeout_for(token.tool)
            )
        except asyncio.TimeoutError:
            out = ActionResult(ok=False, message="Undo took too long.", error="timeout")
        except Exception as exc:
            logger.exception("undo of %s failed", token.tool)
            out = ActionResult(
                ok=False, message="I couldn't undo that.", error=type(exc).__name__
            )
        self._record(
            reverse, PolicyDecision(Decision.ALLOW, RiskLevel.L1, "undo", "undo"), out
        )
        if out.ok:
            self._undone.add(original.action_id)
            mark = getattr(self.guardian, "mark_undone", None)
            if callable(mark):
                try:
                    mark(original.action_id)
                except Exception:
                    logger.exception("guardian.mark_undone failed")
            what = token.description or result.message or original.tool
            return ActionResult(
                ok=True, message=out.message or f"Undone: {what}", output=out.output
            )
        return out


__all__ = [
    "DEFAULT_TOOL_TIMEOUT_S",
    "Executor",
    "ExecutorHooks",
    "TOOL_TIMEOUTS_S",
    "current_confirm_hook",
]

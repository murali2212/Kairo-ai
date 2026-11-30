"""User policy rules (TOML) for Guardian.

Rules live in a TOML file, either as top-level ``[[rules]]`` tables or as
``[[guardian.rules]]`` inside ``kairo.toml`` (spec section 9)::

    [[rules]]
    id = "downloads-moves"
    allow = "files.move"                 # or confirm = ..., block = ...
    where = "path within ~/Downloads"    # spec shorthand, string or list

    [[rules]]
    block = ["shell.run"]
    command = "(?i)\\bgit\\s+push\\s+--force"
    origin = ["agent", "remote"]

    [[rules]]
    allow = "shell.run"
    command = "^bcdedit /set"
    owner_unlock = true                  # may lift an L3 block (audited)

Conditions: ``path_within`` (folders), ``app`` (app name equals),
``command`` (regex), ``origin``. All given conditions must hold.
Precedence is block > owner_unlock (L3) > confirm > allow; see
``kairo.guardian.policy``.
"""

from __future__ import annotations

import difflib
import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from kairo.assistant.contracts import TOOL_CATALOG, Action, Decision, Origin
from kairo.guardian.winpaths import PathContext, WinPath, normalize

_KINDS = {"allow": Decision.ALLOW, "confirm": Decision.CONFIRM, "block": Decision.BLOCK}
_KEYS = frozenset(
    {
        "id",
        "allow",
        "confirm",
        "block",
        "tool",
        "decision",
        "where",
        "path_within",
        "app",
        "command",
        "origin",
        "owner_unlock",
        "reason",
        "description",
    }
)
_WHERE = (
    (re.compile(r"^path\s+(?:within|in|under|inside)\s+(.+)$", re.I), "path_within"),
    (re.compile(r"^app\s+(?:is|equals|==?)\s+(.+)$", re.I), "app"),
    (re.compile(r"^command\s+(?:matches|~=?)\s+(.+)$", re.I), "command"),
    (re.compile(r"^origin\s+(?:is|in|==?)\s+(.+)$", re.I), "origin"),
)


class RulesError(ValueError):
    """A rules file is invalid. The message says where and how to fix it."""


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    decision: Decision
    tools: tuple[str, ...]
    path_within: tuple[WinPath, ...] = ()
    apps: tuple[str, ...] = ()
    command: re.Pattern[str] | None = None
    origins: frozenset[Origin] = frozenset()
    owner_unlock: bool = False
    reason: str = ""

    def applies(
        self, action: Action, paths: Iterable[WinPath], segments: list[str]
    ) -> bool:
        """True if every condition of this rule holds for *action*."""
        if not any(fnmatch.fnmatchcase(action.tool, t) for t in self.tools):
            return False
        if self.origins and action.origin not in self.origins:
            return False
        if self.path_within:
            plist = list(paths)
            if not plist or not all(
                any(p.within(folder) for folder in self.path_within) for p in plist
            ):
                return False
        if self.apps:
            names = _app_names(action.args)
            if not names or not all(n in self.apps for n in names):
                return False
        if self.command is not None:
            command = str(action.args.get("command", ""))
            if not command:
                return False
            if self.decision is Decision.ALLOW:
                parts = [s for s in segments if s.strip()] or [command]
                if not all(self.command.search(s) for s in parts):
                    return False
            elif not (
                self.command.search(command)
                or any(self.command.search(s) for s in segments)
            ):
                return False
        return True


@dataclass(frozen=True, slots=True)
class RuleSet:
    rules: tuple[Rule, ...] = ()
    warnings: tuple[str, ...] = ()
    source: str = ""

    def matching(
        self, action: Action, paths: Iterable[WinPath], segments: list[str]
    ) -> list[Rule]:
        plist = list(paths)
        return [r for r in self.rules if r.applies(action, plist, segments)]

    def by_id(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)


def _app_names(args: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for key in ("app", "name"):
        if isinstance(args.get(key), str) and args[key].strip():
            names.append(args[key].strip().casefold())
            break
    items = args.get("items")
    if isinstance(items, list):
        names.extend(
            str(i["app"]).strip().casefold()
            for i in items
            if isinstance(i, dict) and i.get("app")
        )
    return names


def load_rules(path: str | Path, ctx: PathContext) -> RuleSet:
    """Read and validate a rules file. A missing file means no rules."""
    import tomllib

    p = Path(path)
    if not p.exists():
        return RuleSet(source=str(p))
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise RulesError(f"{p}: not valid TOML: {exc}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise RulesError(f"{p}: cannot read rules file: {exc}") from exc
    return parse_rules(data, ctx, source=str(p))


def parse_rules(
    data: dict[str, Any], ctx: PathContext, *, source: str = "rules"
) -> RuleSet:
    """Validate already-parsed TOML data."""
    entries = data.get("rules")
    if entries is None and isinstance(data.get("guardian"), dict):
        entries = data["guardian"].get("rules")
    if entries is None:
        return RuleSet(source=source)
    if not isinstance(entries, list):
        raise RulesError(f"{source}: 'rules' must be an array of tables ([[rules]])")
    rules: list[Rule] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        rule = _parse_rule(entry, index, ctx, source, warnings)
        if rule.id in seen:
            raise RulesError(f"{source}: rule #{index}: duplicate id {rule.id!r}")
        seen.add(rule.id)
        rules.append(rule)
    return RuleSet(tuple(rules), tuple(warnings), source)


def _parse_rule(
    entry: Any, index: int, ctx: PathContext, source: str, warnings: list[str]
) -> Rule:
    where = f"{source}: rule #{index}"
    if not isinstance(entry, dict):
        raise RulesError(f"{where}: each rule must be a table")
    if isinstance(entry.get("id"), str) and entry["id"].strip():
        where += f" ({entry['id']!r})"
    for key in entry:
        if key not in _KEYS:
            hint = difflib.get_close_matches(key, sorted(_KEYS), n=1)
            tip = f" (did you mean {hint[0]!r}?)" if hint else ""
            raise RulesError(f"{where}: unknown key {key!r}{tip}")
    decision, tools = _decision_and_tools(entry, where)
    conditions: dict[str, list[str]] = {}
    for clause in _strings(entry.get("where", []), where, "where"):
        for pattern, key in _WHERE:
            m = pattern.match(clause.strip())
            if m:
                conditions.setdefault(key, []).append(m.group(1).strip().strip("'\""))
                break
        else:
            raise RulesError(
                f"{where}: cannot understand where = {clause!r}; use e.g. "
                "'path within ~/Downloads', 'app is spotify', "
                "'command matches ^git ', or 'origin is voice'"
            )
    for key in ("path_within", "app", "command", "origin"):
        if key in entry:
            conditions.setdefault(key, []).extend(_strings(entry[key], where, key))
    folders = []
    for raw in conditions.get("path_within", []):
        folder = normalize(raw, ctx)
        if not folder.absolute or folder.unresolved:
            raise RulesError(f"{where}: path within {raw!r} is not an absolute folder")
        folders.append(folder)
    command = None
    patterns = conditions.get("command", [])
    if len(patterns) > 1:
        raise RulesError(f"{where}: give one command regex (combine them with |)")
    if patterns:
        try:
            command = re.compile(patterns[0], re.IGNORECASE)
        except re.error as exc:
            raise RulesError(
                f"{where}: invalid command regex {patterns[0]!r}: {exc}"
            ) from exc
    origins = set()
    for raw in conditions.get("origin", []):
        for name in re.split(r"[,\s]+", raw.casefold()):
            if not name:
                continue
            try:
                origins.add(Origin(name))
            except ValueError:
                valid = ", ".join(o.value for o in Origin)
                raise RulesError(
                    f"{where}: unknown origin {name!r} (valid: {valid})"
                ) from None
    unlock = entry.get("owner_unlock", False)
    if not isinstance(unlock, bool):
        raise RulesError(f"{where}: owner_unlock must be true or false")
    if unlock and decision is Decision.BLOCK:
        warnings.append(f"{where}: owner_unlock has no effect on a block rule")
    for tool in tools:
        if not any(ch in tool for ch in "*?[") and tool not in TOOL_CATALOG:
            hint = difflib.get_close_matches(tool, list(TOOL_CATALOG), n=1)
            tip = f" (did you mean {hint[0]!r}?)" if hint else ""
            warnings.append(f"{where}: {tool!r} is not a built-in tool{tip}")
    rule_id = entry.get("id") if isinstance(entry.get("id"), str) else ""
    reason = entry.get("reason", entry.get("description", ""))
    return Rule(
        id=rule_id.strip() or f"rule-{index}",
        decision=decision,
        tools=tools,
        path_within=tuple(folders),
        apps=tuple(a.casefold() for a in conditions.get("app", [])),
        command=command,
        origins=frozenset(origins),
        owner_unlock=unlock,
        reason=str(reason),
    )


def _decision_and_tools(
    entry: dict[str, Any], where: str
) -> tuple[Decision, tuple[str, ...]]:
    kinds = [k for k in _KINDS if k in entry]
    if "decision" in entry or "tool" in entry:
        if kinds:
            raise RulesError(
                f"{where}: use either '{kinds[0]} = <tool>' or tool + decision"
            )
        value = str(entry.get("decision", "")).casefold()
        if value not in _KINDS:
            raise RulesError(f"{where}: decision must be allow, confirm or block")
        return _KINDS[value], _tools(entry.get("tool"), where)
    if len(kinds) != 1:
        found = " and ".join(kinds) if kinds else "none"
        raise RulesError(
            f"{where}: needs exactly one of allow/confirm/block (found {found})"
        )
    return _KINDS[kinds[0]], _tools(entry[kinds[0]], where)


def _tools(value: Any, where: str) -> tuple[str, ...]:
    tools = tuple(t.strip() for t in _strings(value, where, "tool") if t.strip())
    if not tools:
        raise RulesError(f"{where}: name at least one tool (for example 'files.move')")
    return tools


def _strings(value: Any, where: str, key: str) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    raise RulesError(f"{where}: {key} must be a string or a list of strings")


__all__ = ["Rule", "RuleSet", "RulesError", "load_rules", "parse_rules"]

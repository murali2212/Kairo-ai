"""Rules validation, rule precedence matrix, taint/origin matrix."""

from __future__ import annotations

import itertools
import textwrap
from pathlib import Path

import pytest

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    Action,
    Decision,
    Origin,
    PolicyDecision,
    RiskLevel,
)
from kairo.guardian import (
    RulesError,
    build_guardian,
    confirmation_satisfied,
    load_rules,
    parse_rules,
)
from kairo.guardian.analysis import TAINT_EXEMPT, Assessment
from kairo.guardian.policy import decide, is_owner_unlock
from kairo.guardian.rules import Rule, RuleSet
from kairo.guardian.winpaths import PathContext, normalize

CTX = PathContext.build(fake=True)
A, C, B = Decision.ALLOW, Decision.CONFIRM, Decision.BLOCK
L0, L1, L2, L3 = RiskLevel.L0, RiskLevel.L1, RiskLevel.L2, RiskLevel.L3


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "rules.toml"
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


# -- loading and validation ------------------------------------------------------


def test_spec_style_rules_load(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
        [guardian]
        panic_key = "ctrl+alt+end"

        [[guardian.rules]]
        allow = "files.move"
        where = "path within ~/Downloads"

        [[guardian.rules]]
        id = "no-force-push"
        block = ["shell.run"]
        command = "git\\\\s+push\\\\s+--force"
        origin = ["agent", "remote"]
        """,
    )
    rules = load_rules(path, CTX)
    assert [r.id for r in rules.rules] == ["rule-1", "no-force-push"]
    first, second = rules.rules
    assert first.decision is A and first.tools == ("files.move",)
    assert first.path_within[0].text == "c:\\users\\owner\\downloads"
    assert second.origins == {Origin.AGENT, Origin.REMOTE}
    assert rules.warnings == ()


def test_structured_rule_and_where_variants() -> None:
    rules = parse_rules(
        {
            "rules": [
                {
                    "tool": ["windows.*"],
                    "decision": "confirm",
                    "where": ["app is Chrome", "origin in remote, agent"],
                },
                {"allow": "shell.run", "where": "command matches ^git "},
            ]
        },
        CTX,
    )
    assert rules.rules[0].apps == ("chrome",)
    assert rules.rules[0].origins == {Origin.REMOTE, Origin.AGENT}
    assert rules.rules[1].command is not None


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ({"alow": "files.move"}, "did you mean 'allow'"),
        ({"allow": "a", "block": "b"}, "exactly one of allow/confirm/block"),
        ({}, "exactly one of allow/confirm/block"),
        ({"allow": []}, "name at least one tool"),
        ({"allow": 3}, "must be a string or a list"),
        ({"allow": "x", "where": "path near ~"}, "cannot understand where"),
        ({"allow": "x", "path_within": "Downloads"}, "not an absolute folder"),
        ({"allow": "x", "command": "("}, "invalid command regex"),
        ({"allow": "x", "command": ["a", "b"]}, "one command regex"),
        ({"allow": "x", "origin": "phone"}, "unknown origin 'phone'"),
        ({"allow": "x", "owner_unlock": "yes"}, "owner_unlock must be true or false"),
        ({"tool": "x", "decision": "maybe"}, "decision must be allow"),
        ({"tool": "x", "decision": "allow", "allow": "y"}, "either"),
        ("not a table", "must be a table"),
    ],
)
def test_validation_errors(rule: object, message: str) -> None:
    with pytest.raises(RulesError, match=message):
        parse_rules({"rules": [rule]}, CTX, source="r.toml")


def test_duplicate_ids_and_bad_container() -> None:
    with pytest.raises(RulesError, match="duplicate id"):
        parse_rules(
            {"rules": [{"id": "a", "allow": "x"}, {"id": "a", "block": "y"}]}, CTX
        )
    with pytest.raises(RulesError, match="array of tables"):
        parse_rules({"rules": {"allow": "x"}}, CTX)
    assert parse_rules({}, CTX).rules == ()


def test_warnings_for_unknown_tools_and_useless_unlock() -> None:
    rules = parse_rules(
        {"rules": [{"allow": "files.mov"}, {"block": "x.*", "owner_unlock": True}]}, CTX
    )
    assert "did you mean 'files.move'" in rules.warnings[0]
    assert "no effect on a block rule" in rules.warnings[1]


def test_invalid_toml_and_missing_file(tmp_path: Path) -> None:
    with pytest.raises(RulesError, match="not valid TOML"):
        load_rules(write(tmp_path, "[[rules]\nallow ="), CTX)
    assert load_rules(tmp_path / "missing.toml", CTX).rules == ()
    bad = tmp_path / "bin.toml"
    bad.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(RulesError, match="cannot read"):
        load_rules(bad, CTX)


# -- rule matching ---------------------------------------------------------------


def test_path_within_requires_every_path_inside() -> None:
    rule = Rule("r", A, ("files.*",), path_within=(normalize("~/Downloads", CTX),))
    inside = [normalize("~/Downloads/a", CTX), normalize("~/Downloads/b", CTX)]
    mixed = [*inside, normalize("~/Documents/c", CTX)]
    act = Action("files.move", {})
    assert rule.applies(act, inside, [])
    assert not rule.applies(act, mixed, [])
    assert not rule.applies(act, [], [])


def test_app_and_command_conditions() -> None:
    rule = Rule("r", A, ("windows.*",), apps=("chrome",))
    assert rule.applies(Action("windows.place", {"app": "Chrome"}), [], [])
    assert not rule.applies(Action("windows.place", {"app": "Edge"}), [], [])
    layout = {"items": [{"app": "chrome"}, {"app": "edge"}]}
    assert not rule.applies(Action("windows.layout", layout), [], [])
    assert not rule.applies(Action("windows.place", {}), [], [])
    import re

    allow = Rule("a", A, ("shell.run",), command=re.compile("^git ", re.I))
    act = Action("shell.run", {"command": "git status; Remove-Item x"})
    assert not allow.applies(act, [], ["git status", "Remove-Item x"])
    assert allow.applies(Action("shell.run", {"command": "git log"}), [], ["git log"])
    block = Rule("b", B, ("shell.run",), command=re.compile("Remove-Item", re.I))
    assert block.applies(act, [], ["git status", "Remove-Item x"])
    assert not block.applies(Action("shell.run", {}), [], [])


# -- precedence matrix ------------------------------------------------------------


def _assess(level: RiskLevel) -> Assessment:
    return Assessment(level, [f"base {level.name}"], prompt="Do it?")


KINDS = {
    "block": Rule("blk", B, ("*",)),
    "unlock_allow": Rule("unl", A, ("*",), owner_unlock=True),
    "confirm": Rule("cnf", C, ("*",)),
    "allow": Rule("alw", A, ("*",)),
}
BASE = {L0: A, L1: A, L2: C, L3: B}


def _expected(level: RiskLevel, present: set[str]) -> tuple[Decision, str]:
    if "block" in present:
        return B, "blk"
    if level == L3:
        return (A, "unl") if "unlock_allow" in present else (B, "")
    if "confirm" in present:
        return (C, "cnf") if BASE[level] is A else (C, "")
    allow = next((k for k in ("unlock_allow", "allow") if k in present), None)
    if allow and BASE[level] is C:
        return A, KINDS[allow].id
    return BASE[level], ""


@pytest.mark.parametrize("level", [L0, L1, L2, L3])
@pytest.mark.parametrize(
    "present",
    [set(c) for n in range(len(KINDS) + 1) for c in itertools.combinations(KINDS, n)],
    ids=lambda p: "+".join(sorted(p)) or "none",
)
def test_rule_precedence_matrix(level: RiskLevel, present: set[str]) -> None:
    rules = RuleSet(tuple(KINDS[k] for k in KINDS if k in present))
    got = decide(Action("files.write", {}), _assess(level), rules)
    want_decision, want_rule = _expected(level, present)
    assert (got.decision, got.rule_id) == (want_decision, want_rule)
    assert got.level == level  # rules never change the level itself
    if want_rule == "unl":
        assert is_owner_unlock(got)


def test_confirm_unlock_on_l3_is_honoured() -> None:
    rules = RuleSet((Rule("u", C, ("*",), owner_unlock=True),))
    got = decide(Action("shell.run", {}), _assess(L3), rules)
    assert got.decision is C and is_owner_unlock(got)


# -- taint and origin matrix -------------------------------------------------------


def _matrix_expected(
    level: RiskLevel, origin: Origin, tainted: bool, tool: str, strict: bool
) -> Decision:
    decision = BASE[level]
    if origin is Origin.REMOTE and strict and level == L1:
        decision = C
    if tainted and level >= L1 and tool not in TAINT_EXEMPT and decision is A:
        decision = C
    if origin is Origin.REPLAY:
        spec = TOOL_CATALOG.get(tool)
        if spec is None or not spec.replayable or level > L1:
            decision = B
    return decision


@pytest.mark.parametrize("level", [L0, L1, L2, L3])
@pytest.mark.parametrize("origin", list(Origin))
@pytest.mark.parametrize("tainted", [False, True])
@pytest.mark.parametrize(
    "tool", ["apps.open", "windows.place", "web.open", "email.send"]
)
@pytest.mark.parametrize("strict", [True, False])
def test_taint_and_origin_matrix(
    level: RiskLevel, origin: Origin, tainted: bool, tool: str, strict: bool
) -> None:
    action = Action(tool, {}, origin=origin, tainted=tainted)
    got = decide(action, _assess(level), RuleSet(), strict_remote=strict)
    assert got.decision is _matrix_expected(level, origin, tainted, tool, strict)
    if tainted and level >= L2:
        assert got.decision is not A


def test_allow_rule_cannot_downgrade_tainted_l2() -> None:
    rules = RuleSet((Rule("a", A, ("*",)), Rule("u", A, ("*",), owner_unlock=True)))
    got = decide(Action("files.delete", {}, tainted=True), _assess(L2), rules)
    assert got.decision is C
    assert got.prompt.startswith("This came from untrusted content.")
    tainted_l1 = decide(Action("web.open", {}, tainted=True), _assess(L1), rules)
    assert tainted_l1.decision is A and tainted_l1.rule_id == "a"


def test_owner_unlock_of_tainted_or_remote_l3_still_confirms() -> None:
    rules = RuleSet((Rule("u", A, ("*",), owner_unlock=True),))
    for action in (
        Action("shell.run", {}, tainted=True),
        Action("shell.run", {}, origin=Origin.REMOTE),
    ):
        assert decide(action, _assess(L3), rules).decision is C


def test_remote_downgrade_requires_rule_naming_remote() -> None:
    generic = RuleSet((Rule("g", A, ("*",)),))
    remote = RuleSet((Rule("r", A, ("*",), origins=frozenset({Origin.REMOTE})),))
    act = Action("apps.open", {}, origin=Origin.REMOTE)
    assert decide(act, _assess(L1), generic).decision is C
    assert decide(act, _assess(L1), remote).decision is A
    assert decide(act, _assess(L1), generic, strict_remote=False).decision is A


def test_replay_cannot_be_rescued_by_rules() -> None:
    rules = RuleSet((Rule("u", A, ("*",), owner_unlock=True),))
    act = Action("files.delete", {}, origin=Origin.REPLAY)
    got = decide(act, _assess(L2), rules)
    assert got.decision is B and "replay" in got.reason


def test_halted_blocks_all_but_cancel() -> None:
    assert (
        decide(Action("apps.list"), _assess(L0), RuleSet(), halted=True).decision is B
    )
    cancel = decide(Action("assistant.cancel"), _assess(L0), RuleSet(), halted=True)
    assert cancel.decision is A


def test_confirmation_satisfied() -> None:
    allow = PolicyDecision(A, L1)
    block = PolicyDecision(B, L3)
    confirm = PolicyDecision(C, L2)
    assert confirmation_satisfied(allow, via_click=False, speaker_verified=False)
    assert not confirmation_satisfied(block, via_click=True, speaker_verified=True)
    assert not confirmation_satisfied(confirm, via_click=False, speaker_verified=False)
    assert confirmation_satisfied(confirm, via_click=True, speaker_verified=False)
    assert confirmation_satisfied(confirm, via_click=False, speaker_verified=True)


# -- end to end through the engine ---------------------------------------------------


def test_engine_applies_rules_file(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
        [[rules]]
        id = "dl"
        allow = "files.delete"
        where = "path within ~/Downloads"

        [[rules]]
        id = "never-chrome"
        block = "apps.close"
        app = "chrome"

        [[rules]]
        id = "bcd"
        allow = "shell.run"
        command = "^bcdedit /set"
        owner_unlock = true
        """,
    )
    g = build_guardian(fake=True, rules_path=path)
    dl = g.authorize(Action("files.delete", {"paths": ["~/Downloads/a.zip"]}))
    assert (dl.decision, dl.rule_id) == (A, "dl")
    outside = g.authorize(Action("files.delete", {"paths": ["~/Documents/a.zip"]}))
    assert outside.decision is C
    assert g.authorize(Action("apps.close", {"name": "Chrome"})).decision is B
    bcd = g.authorize(Action("shell.run", {"command": "bcdedit /set x y"}))
    assert (bcd.decision, bcd.rule_id) == (A, "bcd") and is_owner_unlock(bcd)
    chained = g.authorize(Action("shell.run", {"command": "bcdedit /set x; format c:"}))
    assert chained.decision is B


def test_engine_hot_reloads_rules_and_keeps_old_on_error(tmp_path: Path) -> None:
    import os

    path = write(tmp_path, '[[rules]]\nblock = "apps.open"\n')
    g = build_guardian(fake=True, rules_path=path)
    g._rules_interval = 0.0
    act = Action("apps.open", {"name": "x"})
    assert g.authorize(act).decision is B
    path.write_text('[[rules]]\nalow = "apps.open"\n', encoding="utf-8")
    os.utime(path, (1, 1))
    assert g.authorize(act).decision is B  # invalid file: old rules stay
    assert "did you mean 'allow'" in g.rules_error
    path.write_text("", encoding="utf-8")
    os.utime(path, (2, 2))
    assert g.authorize(act).decision is A
    assert g.rules_error == ""
    with pytest.raises(RulesError):
        write(tmp_path, "[[rules]]\nallow = 1\n")
        g.reload_rules()


def test_build_rejects_invalid_rules(tmp_path: Path) -> None:
    with pytest.raises(RulesError):
        build_guardian(fake=True, rules_path=write(tmp_path, "[[rules]]\nfoo = 1\n"))

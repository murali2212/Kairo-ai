"""Platform confirmation callbacks fail closed (no more blanket auto-approve)."""

from __future__ import annotations

import io
import re
from pathlib import Path

from kairo.security.confirm import deny_confirm, interactive_confirm


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_deny_confirm_denies() -> None:
    assert deny_confirm("run rm -rf /?") is False


def test_interactive_confirm_denies_without_a_terminal(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))  # piped, not a TTY
    assert interactive_confirm("delete everything?") is False


def test_interactive_confirm_asks_on_a_terminal(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for typed, expected in [("y", True), ("YES", True), ("", False), ("n", False)]:
        monkeypatch.setattr("sys.stdin", _Tty())
        monkeypatch.setattr("builtins.input", lambda _p, t=typed: t)
        assert interactive_confirm("ok?") is expected


def test_no_inherited_entry_point_auto_approves() -> None:
    src = Path(__file__).resolve().parents[2] / "src" / "kairo"
    bad = re.compile(r"lambda\s+_?prompt\s*:\s*True")
    offenders = [
        str(p.relative_to(src))
        for p in src.rglob("*.py")
        if "assistant" not in p.parts
        and p.name
        not in {"confirm.py", "agent_cmd.py"}  # agent_cmd: explicit --auto-approve flag
        and bad.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []

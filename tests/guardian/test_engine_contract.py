"""Guardian satisfies the shared GuardianEngine protocol."""

from __future__ import annotations

from pathlib import Path

from kairo.assistant.contracts import Action, Decision
from kairo.assistant.interfaces import GuardianEngine
from kairo.guardian import Guardian, build_guardian


def test_build_guardian_matches_protocol(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    g = build_guardian(fake=True)
    assert isinstance(g, Guardian) and isinstance(g, GuardianEngine)
    assert g.audit.path is None and g.journal.path is None
    assert list(tmp_path.iterdir()) == []  # fake mode writes nothing


def test_fake_mode_is_deterministic() -> None:
    a, b = build_guardian(fake=True), build_guardian(fake=True)
    action = Action(
        "shell.run",
        {"command": "Remove-Item .\\x -Recurse"},
        request_id="r",
        action_id="a",
    )
    da, db = a.authorize(action), b.authorize(action)
    assert da == db and da.decision is Decision.CONFIRM
    a.record(action, da, None)
    b.record(action, db, None)
    assert a.audit.tail_hash == b.audit.tail_hash

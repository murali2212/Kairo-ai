"""Audit chain, undo journal, panic switch and engine record/undo tests."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

import pytest

from kairo.assistant.contracts import (
    UNDO_ARG,
    Action,
    ActionResult,
    Decision,
    Origin,
    PolicyDecision,
    RiskLevel,
    UndoToken,
)
from kairo.guardian import AuditLog, UndoJournal, build_guardian
from kairo.guardian.redact import REDACTED, redact_value

ALLOW = PolicyDecision(Decision.ALLOW, RiskLevel.L1, "ok")


def _log(tmp_path: Path, **kw) -> AuditLog:
    ticks = iter(range(1, 10_000))
    return AuditLog(tmp_path / "audit.jsonl", clock=lambda: float(next(ticks)), **kw)


# -- audit ---------------------------------------------------------------------------


def test_chain_links_and_verifies(tmp_path: Path) -> None:
    log = _log(tmp_path)
    first = log.append("action", tool="apps.open")
    second = log.append("action", tool="apps.close")
    assert first["seq"] == 1 and first["prev"] == ""
    assert second["prev"] == first["hash"] and second["seq"] == 2
    assert log.verify_chain().ok and log.verify_chain().records == 2
    reopened = _log(tmp_path)
    third = reopened.append("panic")
    assert third["prev"] == second["hash"] and third["seq"] == 3
    assert reopened.verify_chain().ok


@pytest.mark.parametrize(
    ("tamper", "error"),
    [
        (
            lambda lines: lines.__setitem__(
                1, lines[1].replace("apps.close", "apps.kill")
            ),
            "modified",
        ),
        (lambda lines: lines.pop(1), "prev hash does not match"),
        (lambda lines: lines.insert(1, "not json\n"), "not valid JSON"),
        (lambda lines: lines.insert(1, "\n"), "blank line"),
        (lambda lines: lines.__setitem__(0, '{"a": 1}\n'), "no hash chain"),
    ],
)
def test_tampering_is_detected(tmp_path: Path, tamper, error: str) -> None:
    log = _log(tmp_path)
    for tool in ("apps.open", "apps.close", "files.delete"):
        log.append("action", tool=tool)
    path = tmp_path / "audit.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    tamper(lines)
    path.write_text("".join(lines), encoding="utf-8")
    status = log.verify_chain()
    assert not status.ok and error in status.error


def test_rehashed_edit_is_caught_by_next_link(tmp_path: Path) -> None:
    from kairo.guardian.audit import record_hash

    log = _log(tmp_path)
    for tool in ("a", "b", "c"):
        log.append("action", tool=tool)
    path = tmp_path / "audit.jsonl"
    recs = [json.loads(x) for x in path.read_text().splitlines()]
    recs[1]["tool"] = "evil"
    recs[1]["hash"] = record_hash(recs[1]["prev"], recs[1])
    path.write_text("".join(json.dumps(r) + "\n" for r in recs))
    status = log.verify_chain()
    assert not status.ok and status.line == 3


def test_truncation_is_detected_by_head(tmp_path: Path) -> None:
    log = _log(tmp_path)
    for tool in ("a", "b", "c"):
        log.append("action", tool=tool)
    path = tmp_path / "audit.jsonl"
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(lines[:2]))
    status = log.verify_chain()
    assert not status.ok and "truncated" in status.error
    (tmp_path / "audit.jsonl.head").write_text("{bad")
    assert "unreadable" in log.verify_chain().error


def test_rotation_keeps_chain_across_files(tmp_path: Path) -> None:
    log = _log(tmp_path, max_bytes=1024, backups=3)
    for i in range(40):
        log.append("action", tool="apps.open", args={"n": i, "pad": "x" * 60})
    files = log.files()
    assert [f.name for f in files] == [
        "audit.jsonl.3",
        "audit.jsonl.2",
        "audit.jsonl.1",
        "audit.jsonl",
    ]
    assert all(f.stat().st_size <= 1024 for f in files)
    status = log.verify_chain()
    assert status.ok, status
    records = log.records()
    assert records[-1]["seq"] == 40 and records[0]["seq"] > 1  # oldest rotated away
    assert [r["seq"] for r in records] == list(range(records[0]["seq"], 41))


def test_rotation_without_backups(tmp_path: Path) -> None:
    log = _log(tmp_path, max_bytes=1024, backups=0)
    for i in range(30):
        log.append("action", n=i, pad="y" * 80)
    assert log.files() == [tmp_path / "audit.jsonl"]
    assert log.verify_chain().ok


def test_memory_log_and_non_json_values() -> None:
    log = AuditLog(None)

    class Odd:
        def __str__(self) -> str:
            return "odd"

    rec = log.append("action", value=Odd(), path=Path("x"))
    assert rec["seq"] == 1 and rec["value"] == "odd" and rec["path"] == "x"
    assert log.verify_chain().ok and log.records()[0]["hash"] == log.tail_hash
    assert log.files() == []


def test_redaction() -> None:
    args = {
        "api_key": "sk-abcdefghijklmnopqrstuvwxyz",
        "command": "curl -H 'Authorization: Bearer abcdefghijklmnopqrstuvwxyz123' x",
        "nested": [{"password": "hunter22"}, b"raw"],
        "text": "x" * 3000,
    }
    out = redact_value(args)
    flat = json.dumps(out)
    assert out["api_key"] == REDACTED
    assert "abcdefghijklmnopqrstuvwxyz123" not in flat
    assert out["nested"] == [{"password": REDACTED}, "[3 bytes]"]
    assert out["text"].endswith("[+1000 chars]")


# -- journal ---------------------------------------------------------------------------


def _done(n: int) -> tuple[Action, ActionResult]:
    action = Action("windows.place", {"app": f"a{n}"}, origin=Origin.VOICE)
    token = UndoToken("windows.place", {"rect": [n, 0, 10, 10]}, f"move {n}")
    return action, ActionResult(ok=True, message=f"moved {n}", undo=token)


def test_journal_persists_and_caps(tmp_path: Path) -> None:
    path = tmp_path / "undo.json"
    journal = UndoJournal(path, max_entries=3)
    for n in range(5):
        journal.push(*_done(n))
    assert len(journal) == 3
    again = UndoJournal(path, max_entries=3)
    action, result = again.last_undoable()  # type: ignore[misc]
    assert action.args == {"app": "a4"} and action.origin is Origin.VOICE
    assert result.undo is not None and result.undo.data == {"rect": [4, 0, 10, 10]}
    assert again.pop()[0].args == {"app": "a4"}  # type: ignore[index]
    assert UndoJournal(path).last_undoable()[0].args == {"app": "a3"}  # type: ignore[index]


def test_journal_pop_matching_and_mark_undone(tmp_path: Path) -> None:
    journal = UndoJournal(tmp_path / "u.json")
    actions = [_done(n) for n in range(3)]
    for a, r in actions:
        journal.push(a, r)
    assert journal.pop_matching("windows.place", {"rect": [1, 0, 10, 10]})
    assert not journal.pop_matching("windows.place", {"rect": [9]})
    assert journal.mark_undone(actions[2][0].action_id)
    assert not journal.mark_undone("nope")
    assert journal.last_undoable()[0].action_id == actions[0][0].action_id  # type: ignore[index]
    journal.pop()
    assert journal.last_undoable() is None and journal.pop() is None


def test_journal_corrupt_file_and_unserialisable(tmp_path: Path) -> None:
    path = tmp_path / "u.json"
    path.write_text("{not json")
    journal = UndoJournal(path)
    assert len(journal) == 0 and (tmp_path / "u.json.corrupt").exists()
    action = Action("files.move", {})
    result = ActionResult(ok=True, undo=UndoToken("files.move", {"obj": object()}))
    journal.push(action, result)
    assert journal.last_undoable() is not None  # kept in memory
    assert json.loads(path.read_text())["entries"] == []
    with pytest.raises(ValueError):
        journal.push(action, ActionResult(ok=True))


# -- engine record and undo ------------------------------------------------


def test_record_audits_and_journals(tmp_path: Path) -> None:
    g = build_guardian(
        fake=True, audit_path=tmp_path / "a.jsonl", journal_path=tmp_path / "u.json"
    )
    action, result = _done(1)
    g.record(action, ALLOW, result)
    g.record(
        Action("apps.open", {"api_key": "sk-secretsecretsecretsecret"}), ALLOW, None
    )
    g.record(action, PolicyDecision(Decision.BLOCK, RiskLevel.L3, "no"), result)
    g.record(action, ALLOW, ActionResult(ok=False, undo=result.undo))
    assert len(g.journal) == 1
    recs = g.audit.records()
    assert [r["tool"] for r in recs] == ["windows.place", "apps.open"] + [
        "windows.place"
    ] * 2
    assert recs[0]["result"]["undoable"] is True and recs[0]["decision"] == "allow"
    assert recs[1]["args"]["api_key"] == REDACTED and "result" not in recs[1]
    assert g.verify_audit().ok


def test_repeated_undo_walks_back_through_history() -> None:
    """Mirror the executor: record(reverse) then mark_undone(original)."""
    g = build_guardian(fake=True)
    done = [_done(n) for n in range(3)]
    for a, r in done:
        g.record(a, ALLOW, r)
    seen = []
    while (last := g.last_undoable()) is not None:
        original, result = last
        seen.append(original.args["app"])
        reverse = Action(result.undo.tool, {UNDO_ARG: result.undo.data})  # type: ignore[union-attr]
        g.record(reverse, ALLOW, ActionResult(ok=True, message="undone"))
        g.mark_undone(original.action_id)
    assert seen == ["a2", "a1", "a0"]


def test_mark_undone_alone_and_failed_undo_keeps_entry() -> None:
    g = build_guardian(fake=True)
    a, r = _done(7)
    g.record(a, ALLOW, r)
    reverse = Action("windows.place", {UNDO_ARG: r.undo.data})  # type: ignore[union-attr]
    g.record(reverse, ALLOW, ActionResult(ok=False, error="x"))
    assert g.last_undoable() is not None
    assert g.mark_undone(a.action_id) and g.last_undoable() is None
    g.record(a, ALLOW, r)
    assert g.pop_undo() is not None and g.last_undoable() is None


def test_audit_failure_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    g = build_guardian(fake=True)

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(g.audit, "append", boom)
    g.record(Action("apps.open"), ALLOW, None)
    g.panic()
    assert g.audit_errors == 2 and g.is_halted


def test_default_paths_use_config_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KAIRO_GUARDIAN_DIR", str(tmp_path / "g"))
    g = build_guardian()
    g.record(Action("apps.open"), ALLOW, None)
    assert (tmp_path / "g" / "audit.jsonl").exists()
    assert g.journal.path == tmp_path / "g" / "undo.json"


# -- panic ---------------------------------------------------------------------------


def test_panic_blocks_and_fires_callbacks_isolated() -> None:
    g = build_guardian(fake=True)
    calls: list[str] = []
    g.on_panic(lambda: calls.append("a"))
    g.on_panic(lambda: 1 / 0)
    unregister = g.on_panic(lambda: calls.append("c"))
    unregister()
    unregister()
    g.panic()
    assert calls == ["a"] and g.is_halted
    assert g.authorize(Action("apps.list")).decision is Decision.BLOCK
    assert g.authorize(Action("assistant.cancel")).decision is Decision.ALLOW
    g.resume()
    assert not g.is_halted
    assert g.authorize(Action("apps.list")).decision is Decision.ALLOW
    events = [r["event"] for r in g.audit.records()]
    assert events == ["panic", "resume"]
    assert g.audit.records()[0]["callback_failures"] == 1


def test_async_panic_callbacks() -> None:
    g = build_guardian(fake=True)
    hits: list[str] = []

    async def stop() -> None:
        hits.append("async")

    async def bad() -> None:
        raise RuntimeError("x")

    g.on_panic(stop)
    g.on_panic(bad)
    g.panic()  # no running loop: skipped without raising
    assert hits == []

    async def main() -> None:
        g.panic()
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(main())
    assert hits == ["async"]


def test_panic_is_thread_safe_under_concurrency() -> None:
    g = build_guardian(fake=True)
    counter = {"n": 0}
    lock = threading.Lock()

    def cb() -> None:
        with lock:
            counter["n"] += 1

    g.on_panic(cb)
    errors: list[BaseException] = []
    halted_seen = threading.Event()
    start = threading.Barrier(9)

    def panicker() -> None:
        start.wait()
        for _ in range(50):
            g.panic()

    def judge() -> None:
        start.wait()
        try:
            for _ in range(200):
                d = g.authorize(Action("apps.open", {"name": "x"}))
                if d.decision is Decision.BLOCK:
                    halted_seen.set()
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    def registrar() -> None:
        start.wait()
        for _ in range(50):
            g.on_panic(lambda: None)()

    threads = [threading.Thread(target=panicker) for _ in range(4)]
    threads += [threading.Thread(target=judge) for _ in range(4)]
    threads.append(threading.Thread(target=registrar))
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors and counter["n"] == 200
    assert g.is_halted and halted_seen.is_set()
    assert g.authorize(Action("apps.open", {"name": "x"})).decision is Decision.BLOCK
    assert g.verify_audit().ok and len(g.audit.records()) == 200

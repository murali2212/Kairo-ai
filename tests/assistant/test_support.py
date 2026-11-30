"""Tests for the task board, orb tracker, observability and fallbacks."""

from __future__ import annotations

import asyncio
import json
import logging
import time

import pytest

from kairo.assistant.bus import EventBus
from kairo.assistant.contracts import (
    Action,
    ActionResult,
    Decision,
    OrbState,
    Origin,
    Route,
    Topic,
    UndoToken,
)
from kairo.assistant.executor import current_confirm_hook
from kairo.assistant.fallbacks import (
    ConservativeGuardian,
    EchoModelHub,
    NullModelHub,
    NullReflex,
    RuleRouter,
    TextVoice,
)
from kairo.assistant.interfaces import ChatMessage
from kairo.assistant.observability import (
    JsonFormatter,
    RedactingFilter,
    Tracer,
    redact,
    redact_args,
    setup_logging,
)
from kairo.assistant.orb import OrbTracker
from kairo.assistant.tasks import TaskBoard, TaskStatus

# -- task board ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_task_lifecycle_and_announcement() -> None:
    bus = EventBus()
    updates: list[dict] = []
    bus.subscribe(Topic.TASK_UPDATE, lambda t, p: updates.append(dict(p)))
    said: list[str] = []

    async def announce(text: str) -> None:
        said.append(text)

    board = TaskBoard(bus, announce=announce)

    async def body(task, progress):  # type: ignore[no-untyped-def]
        progress("Reading the PDF")
        hook = current_confirm_hook.get()
        hook(True)
        hook(False)
        return "Your summary is ready. It has three points."

    task = board.submit("PDF summary", body)
    assert task.status is TaskStatus.QUEUED
    done = await board.wait(task.id, timeout=2)
    await bus.drain()
    assert done.status is TaskStatus.DONE
    statuses = [u["status"] for u in updates]
    assert statuses == ["queued", "running", "running", "needs_you", "running", "done"]
    assert updates[-1]["detail"] == "Your summary is ready."
    assert said == ["PDF summary is done. Your summary is ready."]
    assert board.list()[0]["status"] == "done" and board.active_count == 0


@pytest.mark.asyncio
async def test_task_failure_cancel_and_concurrency_limit() -> None:
    bus = EventBus()
    said: list[str] = []

    async def announce(text: str) -> None:
        said.append(text)

    board = TaskBoard(bus, announce=announce, max_concurrent=1)
    gate = asyncio.Event()

    async def blocked(task, progress):  # type: ignore[no-untyped-def]
        await gate.wait()
        return "x"

    async def failing(task, progress):  # type: ignore[no-untyped-def]
        raise ValueError("no such file")

    t1 = board.submit("first", blocked)
    t2 = board.submit("second", failing)
    await asyncio.sleep(0.01)
    assert t1.status is TaskStatus.RUNNING and t2.status is TaskStatus.QUEUED
    assert board.cancel(t1.id)
    await board.wait(t1.id, timeout=1)
    await board.wait(t2.id, timeout=1)
    assert t1.status is TaskStatus.FAILED and t1.detail == "Cancelled"
    assert t2.status is TaskStatus.FAILED and "no such file" in t2.error
    assert said == ["I couldn't finish second."]
    assert not board.cancel(t1.id)
    t3 = board.submit("third", blocked)
    await asyncio.sleep(0)
    assert await board.cancel_all() == 1
    assert t3.status is TaskStatus.FAILED


@pytest.mark.asyncio
async def test_task_board_prunes_finished() -> None:
    board = TaskBoard(EventBus(), keep_finished=2)

    async def ok(task, progress):  # type: ignore[no-untyped-def]
        return "long " * 60

    for i in range(4):
        t = board.submit(f"t{i}", ok)
        await board.wait(t.id)
    board.submit("t4", ok)
    assert len(board.list()) <= 3
    assert board.get("nope") is None


# -- orb ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_orb_transitions_and_priorities() -> None:
    bus = EventBus()
    orb = OrbTracker(bus, error_hold_s=0.05)
    states: list[str] = []
    bus.subscribe(Topic.ORB_STATE, lambda t, p: states.append(p["state"]))
    orb.on_voice_event("voice.wake", {})
    orb.turn_started()
    orb.on_voice_event("voice.speaking_start", {})
    orb.set_confirming(True)
    orb.set_confirming(False)
    orb.on_voice_event("voice.speaking_end", {})
    orb.turn_finished()
    orb.set_working(True)
    orb.set_working(False)
    orb.on_voice_event("voice.listening", {"on": True})
    orb.on_voice_event("voice.listening", {"on": False})
    await bus.drain()
    assert states == [
        "listening",
        "thinking",
        "speaking",
        "needs_you",
        "speaking",
        "thinking",
        "idle",
        "working",
        "idle",
        "listening",
        "idle",
    ]
    orb.error()
    assert orb.state is OrbState.ERROR
    # Windows' monotonic clock ticks every ~15.6 ms: leave several ticks of margin.
    time.sleep(0.2)
    assert orb.refresh() is OrbState.IDLE
    orb.error()
    orb.clear_error()
    orb.turn_started()
    orb.reset()
    assert orb.state is OrbState.IDLE and orb.thinking == 0


@pytest.mark.asyncio
async def test_orb_level_is_throttled_and_clamped() -> None:
    bus = EventBus()
    orb = OrbTracker(bus)
    levels: list[float] = []
    bus.subscribe(Topic.ORB_STATE, lambda t, p: levels.append(p["level"]))
    sent = [orb.level(2.0)] + [orb.level(0.5) for _ in range(20)]
    assert sent[0] and not any(sent[1:])
    orb.on_voice_event("voice.level", {"level": -1})
    await bus.drain()
    assert levels == [1.0]
    assert orb.snapshot()["level"] == 0.0


# -- observability --------------------------------------------------------------


def test_redaction_patterns() -> None:
    raw = (
        "openai sk-proj-ABCDEFGHIJKLMNOPQRSTUV anthropic sk-ant-api03-abcdefghijklmnop "
        "google AIzaSyA1234567890abcdefghijklmnopqrstu groq gsk_abcdefghijklmnopqrstuv "
        "Bearer abcdefghijklmnopqrstuvwxyz api_key=hunter2hunter2 token: 'abcdef123'"
    )
    out = redact(raw)
    for secret in (
        "ABCDEFGHIJ",
        "abcdefghijklmnop",
        "AIzaSy",
        "gsk_",
        "hunter2",
        "abcdef123",
    ):
        assert secret not in out, secret
    assert redact_args({"key": "x", "provider": "openai", "n": 3}) == {
        "key": "[REDACTED]",
        "provider": "openai",
        "n": 3,
    }


def test_redacting_filter_and_json_formatter() -> None:
    record = logging.LogRecord(
        "kairo.assistant",
        logging.INFO,
        __file__,
        1,
        "key %s",
        ("sk-abcdefghijklmnopqrstu",),
        None,
    )
    try:
        raise ValueError("sk-zyxwvutsrqponmlkjihgf")
    except ValueError:
        import sys

        record.exc_info = sys.exc_info()
    record.kairo_turn = "turn_1"
    assert RedactingFilter().filter(record)
    line = JsonFormatter().format(record)
    obj = json.loads(line)
    assert obj["msg"] == "key [REDACTED]" and obj["turn"] == "turn_1"
    assert "zyxwv" not in obj["exc"]
    bad = logging.LogRecord("x", logging.INFO, __file__, 1, "%d", ("a",), None)
    assert RedactingFilter().filter(bad) and bad.msg == "%d"
    plain = logging.LogRecord("x", logging.INFO, __file__, 1, "m", None, None)
    try:
        raise KeyError("k")
    except KeyError:
        import sys

        plain.exc_info = sys.exc_info()
    assert "KeyError" in json.loads(JsonFormatter().format(plain))["exc"]


def test_setup_logging_installs_filter_once() -> None:
    root = logging.getLogger()
    saved = list(root.handlers)
    saved_level = logging.getLogger("kairo.assistant").level
    try:
        for h in list(root.handlers):
            root.removeHandler(h)
        setup_logging(json_lines=True)
        setup_logging(json_lines=True)
        assert len(root.handlers) == 1
        filters = [
            f for f in root.handlers[0].filters if isinstance(f, RedactingFilter)
        ]
        assert len(filters) == 1
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
    finally:
        for h in list(root.handlers):
            root.removeHandler(h)
        for h in saved:
            root.addHandler(h)
        logging.getLogger("kairo.assistant").setLevel(saved_level)


def test_tracer_percentiles() -> None:
    tracer = Tracer(capacity=10)
    for i in range(20):
        tr = tracer.begin("x", turn_id=f"t{i}")
        tr.route = "instant"
        with tr.span("reflex"):
            pass
        tr.spans["execute"] = float(i)
        tr.mark("first_audio")
        tr.mark("first_audio")
        tracer.end(tr)
    rep = tracer.latency_report()
    assert rep["execute"]["n"] == 10.0
    assert rep["execute"]["p50"] in (14.0, 15.0) and rep["execute"]["p95"] == 19.0
    assert "first_audio" in rep and "total" in rep
    assert tracer.recent(2)[-1]["turn_id"] == "t19"
    assert Tracer().latency_report() == {}


# -- fallbacks ------------------------------------------------------------------


def test_conservative_guardian_policy_and_journal() -> None:
    g = ConservativeGuardian()
    assert g.authorize(Action("apps.open", {})).decision is Decision.ALLOW
    assert g.authorize(Action("files.delete", {})).decision is Decision.CONFIRM
    assert g.authorize(Action("bogus.tool", {})).decision is Decision.CONFIRM
    tainted = Action("apps.open", {}, tainted=True)
    assert g.authorize(tainted).decision is Decision.CONFIRM
    remote = Action("apps.open", {}, origin=Origin.REMOTE)
    assert g.authorize(remote).decision is Decision.CONFIRM
    assert g.authorize(Action("answer.math", {}, origin=Origin.REMOTE)).decision is (
        Decision.ALLOW
    )
    a = Action("system.volume", {"level": 1})
    g.record(
        a, g.authorize(a), ActionResult(ok=True, undo=UndoToken("system.volume", {}))
    )
    assert g.last_undoable()[0] is a  # type: ignore[index]
    g.mark_undone(a.action_id)
    assert g.last_undoable() is None
    g.panic()
    assert g.is_halted and g.authorize(a).decision is Decision.BLOCK
    g.resume()
    assert not g.is_halted


@pytest.mark.asyncio
async def test_null_and_echo_hubs_and_text_voice() -> None:
    events = [e async for e in NullModelHub().stream("fast", [])]
    assert events[0].kind == "error" and NullModelHub().current() == {}
    echo = EchoModelHub()
    text = "".join(
        [e.text async for e in echo.stream("fast", [ChatMessage("user", "hi there")])]
    )
    assert text.strip() == "(fake fast model) You said: hi there"
    assert echo.current()["smart"] == ["fake:echo"]
    out: list[str] = []
    voice = TextVoice(out.append)
    await voice.start(lambda t: None)
    await voice.speak("Hello.")

    async def gen():  # type: ignore[no-untyped-def]
        yield "A "
        await voice.interrupt()
        yield "B"

    await voice.speak(gen())
    await voice.speak("   ")
    assert out == ["Hello.", "A"] and not voice.is_speaking
    await voice.stop()

    async def asink(text: str) -> None:
        out.append("async:" + text)

    await TextVoice(asink).speak("x")
    assert out[-1] == "async:x"


def test_null_reflex_and_rule_router() -> None:
    r = NullReflex()
    assert not r.handle("open spotify").handled
    assert r.learn("x", [], []) is False and r.forget("x") is False
    router = RuleRouter()
    assert router.route("what time is it").route is Route.EASY
    assert router.route("teach me how to use excel").route is Route.SHOW
    assert (
        router.route("research the best laptops and write a report for me").route
        is Route.AGENT
    )
    assert router.route(" ".join(["word"] * 30)).route is Route.WORK
    easy = router.route("hi")
    assert router.escalate(easy, "failed").model_role == "smart"  # type: ignore[union-attr]
    assert router.escalate(router.route(" ".join(["w"] * 30)), "x") is None

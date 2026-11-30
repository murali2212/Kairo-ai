"""Executor + confirmation broker tests through the real bus."""

from __future__ import annotations

import asyncio
import logging

import pytest

from kairo.assistant.bus import EventBus
from kairo.assistant.confirm import ConfirmationBroker, Outcome, ReplyStatus
from kairo.assistant.contracts import (
    Action,
    ActionResult,
    Decision,
    Origin,
    PolicyDecision,
    RiskLevel,
)
from kairo.assistant.executor import Executor, current_confirm_hook
from kairo.assistant.tools import ToolRegistry

from ._fakes import FakeGuardian, FakeProvider

pytestmark = pytest.mark.asyncio


def make(guardian=None, provider=None, timeout=1.0):  # type: ignore[no-untyped-def]
    bus = EventBus()
    reg = ToolRegistry()
    prov = provider or FakeProvider(
        ["apps.open", "files.delete", "system.volume", "answer.math", "web.search"]
    )
    reg.register(prov)
    g = guardian or FakeGuardian()
    broker = ConfirmationBroker(bus, timeout_s=timeout)
    ex = Executor(bus=bus, guardian=g, registry=reg, broker=broker)
    events: list[tuple[str, dict]] = []
    bus.subscribe("*", lambda t, p: events.append((t, dict(p))))
    return ex, bus, prov, g, broker, events


async def wait_pending(broker: ConfirmationBroker):  # type: ignore[no-untyped-def]
    for _ in range(200):
        if broker.pending is not None:
            return broker.pending
        await asyncio.sleep(0.001)
    raise AssertionError("no pending confirmation")


async def test_allowed_action_runs_and_emits_events() -> None:
    ex, bus, prov, g, _, events = make()
    res = await ex.execute(Action("apps.open", {"name": "Spotify"}))
    await bus.drain()
    assert res.ok and res.message == "Done Spotify."
    assert prov.calls[0].args == {"name": "Spotify"}
    topics = [t for t, _ in events]
    assert topics == ["action.start", "action.end"]
    assert events[1][1]["ok"] is True
    assert g.records[-1][1].decision == Decision.ALLOW


async def test_unknown_tool_and_bad_args_refused_without_running() -> None:
    ex, bus, prov, g, _, events = make()
    r1 = await ex.execute(Action("rm.rf", {}))
    r2 = await ex.execute(Action("apps.open", {"nme": "x"}))
    r3 = await ex.execute(Action("shell.run", {"command": "x"}))  # no provider
    assert (r1.error, r2.error, r3.error) == (
        "unknown_tool",
        "bad_args",
        "unknown_tool",
    )
    assert prov.calls == [] and g.records == []
    await bus.drain()
    assert events == []
    assert ex.stats.refused == 3


async def test_llm_cannot_inject_undo_arg() -> None:
    ex, *_ = make()
    res = await ex.execute(Action("apps.open", {"name": "x", "_undo": {"a": 1}}))
    assert res.error == "bad_args"


async def test_block_publishes_and_records() -> None:
    g = FakeGuardian({"apps.open": Decision.BLOCK})
    ex, bus, prov, _, _, events = make(guardian=g)
    res = await ex.execute(Action("apps.open", {"name": "x"}))
    await bus.drain()
    assert not res.ok and res.error == "blocked"
    assert res.message.startswith("I can't do that")
    assert events == [
        ("guardian.blocked", {"tool": "apps.open", "reason": "block by test"})
    ]
    assert prov.calls == [] and g.records[-1][2] is None


async def test_confirm_click_approve_and_deny() -> None:
    ex, bus, prov, g, broker, events = make()
    task = asyncio.create_task(ex.execute(Action("files.delete", {"paths": ["a"]})))
    pending = await wait_pending(broker)
    assert broker.respond_click(pending.id, True)
    res = await task
    assert res.ok and len(prov.calls) == 1
    await bus.drain()
    req = next(p for t, p in events if t == "guardian.confirm_request")
    assert req["tool"] == "files.delete" and req["level"] == 2
    assert req["needs_voice_or_click"] is True
    resp = next(p for t, p in events if t == "guardian.confirm_response")
    assert resp["approved"] is True and resp["outcome"] == "approved_click"

    task = asyncio.create_task(ex.execute(Action("files.delete", {"paths": ["b"]})))
    pending = await wait_pending(broker)
    broker.respond_click(pending.id, False)
    res = await task
    assert not res.ok and res.error == "denied" and res.message == "Okay, I won't."
    assert len(prov.calls) == 1
    assert not broker.respond_click("nope", True)


async def test_confirm_timeout() -> None:
    ex, _, prov, _, broker, _ = make(timeout=0.05)
    res = await ex.execute(Action("files.delete", {"paths": ["a"]}))
    assert res.error == "timeout" and "No answer" in res.message
    assert prov.calls == [] and broker.pending is None


async def test_spoken_yes_requires_verified_owner_for_voice_requests() -> None:
    ex, _, prov, _, broker, _ = make()
    act = Action("files.delete", {"paths": ["a"]}, origin=Origin.VOICE)
    task = asyncio.create_task(ex.execute(act))
    await wait_pending(broker)
    st = broker.respond_reply(True, origin=Origin.VOICE, speaker_verified=False)
    assert st is ReplyStatus.UNVERIFIED and broker.pending is not None
    st = broker.respond_reply(True, origin=Origin.VOICE, speaker_verified=True)
    assert st is ReplyStatus.ACCEPTED
    assert (await task).ok and len(prov.calls) == 1


async def test_denial_from_anyone_and_typed_yes_accepted() -> None:
    ex, _, prov, _, broker, _ = make()
    task = asyncio.create_task(ex.execute(Action("files.delete", {"paths": ["a"]})))
    await wait_pending(broker)
    broker.respond_reply(False, origin=Origin.VOICE, speaker_verified=False)
    assert (await task).error == "denied"
    task = asyncio.create_task(ex.execute(Action("files.delete", {"paths": ["a"]})))
    await wait_pending(broker)
    assert (
        broker.respond_reply(True, origin=Origin.TEXT, speaker_verified=False)
        is ReplyStatus.ACCEPTED
    )
    assert (await task).ok
    assert (
        broker.respond_reply(True, origin=Origin.TEXT, speaker_verified=False)
        is ReplyStatus.NO_PENDING
    )


async def test_remote_reply_rules() -> None:
    bus = EventBus()
    broker = ConfirmationBroker(bus, timeout_s=1)
    act = Action("apps.open", {"name": "x"}, origin=Origin.REMOTE)
    dec = PolicyDecision(Decision.CONFIRM, RiskLevel.L1, prompt="Open x?")
    task = asyncio.create_task(broker.request(act, dec))
    p = await wait_pending(broker)
    assert p.prompt == "Open x?" and not p.needs_voice_or_click
    assert (
        broker.respond_reply(True, origin=Origin.AGENT, speaker_verified=False)
        is ReplyStatus.UNVERIFIED
    )
    broker.respond_reply(True, origin=Origin.REMOTE, speaker_verified=False)
    assert (await task) is Outcome.APPROVED_TEXT


async def test_cancel_all_and_task_cancellation() -> None:
    bus = EventBus()
    changes: list[bool] = []
    broker = ConfirmationBroker(bus, timeout_s=5, on_change=changes.append)
    dec = PolicyDecision(Decision.CONFIRM, RiskLevel.L2)
    t1 = asyncio.create_task(
        broker.request(Action("files.delete", {"paths": ["a"]}), dec)
    )
    await wait_pending(broker)
    assert "files delete a" in broker.pending.prompt  # type: ignore[union-attr]
    assert broker.cancel_all() == 1
    assert (await t1) is Outcome.CANCELLED
    t2 = asyncio.create_task(broker.request(Action("apps.open", {"name": "x"}), dec))
    await wait_pending(broker)
    t2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t2
    assert broker.pending_count == 0
    assert changes == [True, False, True, False]


async def test_confirm_hook_contextvar_reports_waiting() -> None:
    ex, _, _, _, broker, _ = make()
    states: list[bool] = []
    token = current_confirm_hook.set(states.append)
    try:
        task = asyncio.create_task(ex.execute(Action("files.delete", {"paths": ["a"]})))
        p = await wait_pending(broker)
        broker.respond_click(p.id, True)
        await task
    finally:
        current_confirm_hook.reset(token)
    assert states == [True, False]


async def test_halted_refuses_everything_but_cancel() -> None:
    ex, _, prov, g, _, _ = make()
    g.panic()
    res = await ex.execute(Action("apps.open", {"name": "x"}))
    assert res.error == "halted" and prov.calls == []
    called: list[int] = []
    ex.hooks.cancel = lambda: called.append(1)
    g.overrides["assistant.cancel"] = Decision.ALLOW
    res = await ex.execute(Action("assistant.cancel"))
    assert res.ok and called == [1]


async def test_panic_during_confirmation_does_not_run() -> None:
    ex, _, prov, g, broker, _ = make()
    task = asyncio.create_task(ex.execute(Action("files.delete", {"paths": ["a"]})))
    p = await wait_pending(broker)
    g.panic()
    broker.respond_click(p.id, True)
    assert (await task).error == "halted" and prov.calls == []


async def test_guardian_exceptions_fail_closed() -> None:
    class Exploding(FakeGuardian):
        def authorize(self, action):  # type: ignore[no-untyped-def]
            raise RuntimeError("rules file corrupt")

        def record(self, *a):  # type: ignore[no-untyped-def]
            raise RuntimeError("disk full")

        @property
        def is_halted(self) -> bool:
            return False

    ex, _, prov, *_ = make(guardian=Exploding())
    res = await ex.execute(Action("apps.open", {"name": "x"}))
    assert res.error == "blocked" and prov.calls == []

    class HaltBroken(FakeGuardian):
        @property
        def is_halted(self) -> bool:
            raise RuntimeError

    ex, _, prov, *_ = make(guardian=HaltBroken())
    assert (await ex.execute(Action("apps.open", {"name": "x"}))).error == "halted"


async def test_provider_timeout_exception_and_bad_return(caplog) -> None:  # type: ignore[no-untyped-def]
    async def slow(a):  # type: ignore[no-untyped-def]
        await asyncio.sleep(5)

    def boom(a):  # type: ignore[no-untyped-def]
        raise RuntimeError("token sk-abcdefghijklmnopqrstuvwxyz123456 leaked")

    prov = FakeProvider(
        ["apps.open", "web.search", "answer.math"],
        behaviour={"apps.open": slow, "web.search": boom, "answer.math": lambda a: 42},
    )
    ex, bus, *_, events = make(provider=prov)
    ex._timeouts["apps.open"] = 0.05
    r1 = await ex.execute(Action("apps.open", {"name": "x"}))
    assert r1.error == "timeout" and ex.stats.timeouts == 1
    with caplog.at_level(logging.ERROR):
        r2 = await ex.execute(Action("web.search", {"query": "q"}))
    assert not r2.ok and "sk-abc" not in r2.error and "[REDACTED]" in r2.error
    r3 = await ex.execute(Action("answer.math", {"expression": "1+1"}))
    assert not r3.ok and "TypeError" in r3.error
    await bus.drain()
    ends = [p for t, p in events if t == "action.end"]
    assert [e["ok"] for e in ends] == [False, False, False]


async def test_cancellation_publishes_action_end() -> None:
    gate = asyncio.Event()

    async def wait(a):  # type: ignore[no-untyped-def]
        await gate.wait()

    prov = FakeProvider(["apps.open"], behaviour={"apps.open": wait})
    ex, bus, *_, events = make(provider=prov)
    task = asyncio.create_task(ex.execute(Action("apps.open", {"name": "x"})))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await bus.drain()
    assert events[-1][0] == "action.end" and events[-1][1]["message"] == "Cancelled."


async def test_secret_args_redacted_in_events() -> None:
    ex, bus, *_, events = make()
    await ex.execute(
        Action("web.search", {"query": "my key is sk-ant-abcdefghijklmnop1234"})
    )
    await bus.drain()
    assert "sk-ant" not in str(events)


async def test_execute_many_order_concurrency_and_stop_on_failure() -> None:
    order: list[str] = []

    async def math(a):  # type: ignore[no-untyped-def]
        order.append("start-" + a.args["expression"])
        await asyncio.sleep(0.02)
        order.append("end-" + a.args["expression"])
        return ActionResult(ok=True, message=a.args["expression"])

    prov = FakeProvider(
        ["answer.math", "apps.open", "system.volume"],
        behaviour={
            "answer.math": math,
            "system.volume": lambda a: ActionResult(ok=False, message="no device"),
        },
    )
    ex, *_ = make(provider=prov)
    acts = [
        Action("answer.math", {"expression": "1"}),
        Action("answer.math", {"expression": "2"}),
        Action("apps.open", {"name": "x"}),
        Action("system.volume", {"level": 5}),
        Action("apps.open", {"name": "never"}),
    ]
    results = await ex.execute_many(acts)
    assert [r.ok for r in results] == [True, True, True, False]
    assert order[:2] == ["start-1", "start-2"]  # concurrent L0 batch
    assert [c.args.get("name") for c in prov.calls if c.tool == "apps.open"] == ["x"]


async def test_open_dashboard_and_cancel_builtins() -> None:
    ex, bus, *_, events = make()
    called: list[int] = []

    async def cancel() -> None:
        called.append(1)

    ex.hooks.cancel = cancel
    assert (await ex.execute(Action("ui.open_dashboard"))).ok
    assert (await ex.execute(Action("assistant.cancel"))).message == "Stopped."
    await bus.drain()
    assert called == [1]
    assert [t for t, _ in events].count("ui.open_dashboard") == 1


async def test_undo_reverses_last_undoable_once() -> None:
    ex, _, prov, g, *_ = make()
    assert (await ex.execute(Action("assistant.undo"))).message == (
        "There's nothing to undo."
    )
    await ex.execute(Action("system.volume", {"level": 10}))
    res = await ex.execute(Action("assistant.undo"))
    assert res.ok and res.message == "Reverted system.volume."
    undo_call = prov.calls[-1]
    assert undo_call.tool == "system.volume"
    assert undo_call.args == {"_undo": {"args": {"level": 10}}}
    again = await ex.execute(Action("assistant.undo"))
    assert not again.ok


async def test_undo_failure_paths() -> None:
    async def slow(a):  # type: ignore[no-untyped-def]
        if "_undo" in a.args:
            await asyncio.sleep(5)
        from kairo.assistant.contracts import UndoToken

        return ActionResult(ok=True, undo=UndoToken("apps.open", {}))

    prov = FakeProvider(["apps.open"], behaviour={"apps.open": slow})
    ex, *_ = make(provider=prov)
    ex._timeouts["apps.open"] = 0.05
    await ex.execute(Action("apps.open", {"name": "x"}))
    assert (await ex.execute(Action("assistant.undo"))).error == "timeout"

    def boom(a):  # type: ignore[no-untyped-def]
        if "_undo" in a.args:
            raise OSError("gone")
        from kairo.assistant.contracts import UndoToken

        return ActionResult(ok=True, undo=UndoToken("web.open", {}))

    prov = FakeProvider(["apps.open"], behaviour={"apps.open": boom})
    ex, *_ = make(provider=prov)
    await ex.execute(Action("apps.open", {"name": "x"}))
    assert (await ex.execute(Action("assistant.undo"))).error == "no_undo_provider"

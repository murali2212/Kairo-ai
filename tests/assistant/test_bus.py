"""Tests for the async event bus."""

from __future__ import annotations

import asyncio

import pytest

from kairo.assistant.bus import EventBus
from kairo.assistant.contracts import Topic

pytestmark = pytest.mark.asyncio


async def test_sync_and_async_handlers_receive_in_order() -> None:
    bus = EventBus()
    seen_sync: list[int] = []
    seen_async: list[int] = []

    def sync_handler(topic: str, payload) -> None:  # type: ignore[no-untyped-def]
        seen_sync.append(payload["n"])

    async def async_handler(topic: str, payload) -> None:  # type: ignore[no-untyped-def]
        await asyncio.sleep(0)
        seen_async.append(payload["n"])

    bus.subscribe(Topic.TOKEN, sync_handler)
    bus.subscribe("brain.token", async_handler)
    for n in range(50):
        bus.publish(Topic.TOKEN, {"n": n})
    await bus.drain()
    assert seen_sync == list(range(50))
    assert seen_async == list(range(50))
    assert bus.metrics.delivered == 100


async def test_publish_is_awaitable_and_counts_subscribers() -> None:
    bus = EventBus()
    bus.subscribe("x.y", lambda t, p: None)
    receipt = bus.publish("x.y", {})
    assert receipt.subscribers == 1
    await bus.publish("x.y")  # awaiting is a no-op
    assert (await asyncio.sleep(0)) is None
    assert bus.metrics.published["x.y"] == 2


async def test_wildcard_and_topic_filtering() -> None:
    bus = EventBus()
    got: list[str] = []
    only: list[str] = []
    bus.subscribe("*", lambda t, p: got.append(t))
    bus.subscribe([Topic.PANIC], lambda t, p: only.append(t))
    bus.publish(Topic.TOKEN, {})
    bus.publish(Topic.PANIC, {})
    bus.publish("custom.topic", {})
    await bus.drain()
    assert got == ["brain.token", "guardian.panic", "custom.topic"]
    assert only == ["guardian.panic"]


async def test_handler_errors_are_isolated() -> None:
    bus = EventBus()
    good: list[int] = []

    def bad(topic, payload):  # type: ignore[no-untyped-def]
        raise RuntimeError("boom")

    bus.subscribe("t", bad)
    bus.subscribe("t", lambda t, p: good.append(p["n"]))
    bus.publish("t", {"n": 1})
    bus.publish("t", {"n": 2})
    await bus.drain()
    assert good == [1, 2]
    assert bus.metrics.handler_errors == 2


async def test_slow_handler_does_not_block_publisher_or_others() -> None:
    bus = EventBus()
    gate = asyncio.Event()
    fast: list[int] = []

    async def slow(topic, payload):  # type: ignore[no-untyped-def]
        await gate.wait()

    bus.subscribe("t", slow)
    bus.subscribe("t", lambda t, p: fast.append(1))
    bus.publish("t", {})
    await asyncio.sleep(0.01)
    assert fast == [1]
    gate.set()
    await bus.drain()


async def test_stream_drops_oldest_tokens_but_never_critical_events() -> None:
    bus = EventBus()
    stream = bus.stream("*", maxsize=4)
    bus.publish(Topic.CONFIRM_REQUEST, {"id": "c1"})
    for n in range(10):
        bus.publish(Topic.TOKEN, {"n": n})
    bus.publish(Topic.PANIC, {})
    bus.publish(Topic.ACTION_END, {"ok": True})
    bus.publish(Topic.TASK_UPDATE, {"id": "t"})
    items = []
    while len(stream.queue):
        items.append(await stream.get(timeout=1))
    topics = [t for t, _ in items]
    # all critical events kept, in order
    crit = [t for t in topics if t != "brain.token"]
    assert crit == [
        "guardian.confirm_request",
        "guardian.panic",
        "action.end",
        "tasks.update",
    ]
    assert bus.metrics.dropped["brain.token"] >= 7
    # surviving tokens are the newest ones, still in order
    ns = [p["n"] for t, p in items if t == "brain.token"]
    assert ns == sorted(ns)
    if ns:
        assert ns[-1] == 9


async def test_orb_state_drops_superseded_states_first() -> None:
    bus = EventBus()
    stream = bus.stream([Topic.ORB_STATE, Topic.PANIC], maxsize=2)
    bus.publish(Topic.PANIC, {})
    for state in ("listening", "thinking", "speaking"):
        bus.publish(Topic.ORB_STATE, {"state": state})
    items = [await stream.get(timeout=1) for _ in range(len(stream.queue))]
    assert items[0][0] == "guardian.panic"
    assert items[-1][1]["state"] == "speaking"


async def test_stream_iteration_and_close() -> None:
    bus = EventBus()
    stream = bus.stream(Topic.ANSWER)
    bus.publish(Topic.ANSWER, {"text": "hi"})
    topic, payload = await stream.__anext__()
    assert (topic, payload["text"]) == ("brain.answer", "hi")
    stream.close()
    assert bus.subscriber_count == 0
    with pytest.raises(StopAsyncIteration):
        await stream.__anext__()


async def test_unsubscribe_and_close() -> None:
    bus = EventBus()
    got: list[str] = []
    sub = bus.subscribe("t", lambda t, p: got.append(t))
    bus.publish("t")
    await bus.drain()
    sub.close()
    bus.publish("t")
    await asyncio.sleep(0)
    assert got == ["t"]
    bus.subscribe("t", lambda t, p: None)
    await bus.close()
    assert bus.subscriber_count == 0


async def test_drain_timeout() -> None:
    bus = EventBus()
    gate = asyncio.Event()

    async def stuck(t, p):  # type: ignore[no-untyped-def]
        await gate.wait()

    bus.subscribe("t", stuck)
    bus.publish("t")
    with pytest.raises(TimeoutError):
        await bus.drain(timeout=0.05)
    gate.set()
    await bus.drain()

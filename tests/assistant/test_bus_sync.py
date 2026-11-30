"""Bus behaviour when publishing before the event loop runs."""

from __future__ import annotations

import asyncio

from kairo.assistant.bus import EventBus, topic_key
from kairo.assistant.contracts import Topic


def test_publish_without_loop_is_delivered_on_start() -> None:
    bus = EventBus()
    got: list[str] = []
    bus.subscribe("t", lambda t, p: got.append(t))
    bus.publish("t", {})

    async def main() -> None:
        bus.start()
        await bus.drain()

    asyncio.run(main())
    assert got == ["t"]
    assert topic_key(Topic.PANIC) == "guardian.panic"
    snap = bus.metrics.snapshot()
    assert snap["published"] == 1 and snap["delivered"] == 1

"""Clocks: the real monotonic clock and a virtual clock for deterministic tests.

The hub measures time-to-first-token and enforces latency budgets only through
a :class:`Clock`, so fallback and circuit-breaker behaviour can be tested on a
:class:`VirtualClock` without real waiting.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import time
from typing import Awaitable, TypeVar

T = TypeVar("T")


class Clock:
    """Monotonic real-time clock (seconds)."""

    def now(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    async def wait_for(self, aw: Awaitable[T], timeout: float | None) -> T:
        """Await *aw*; raise ``TimeoutError`` after *timeout* seconds (None = no limit)."""
        if timeout is None:
            return await aw
        return await asyncio.wait_for(aw, max(0.0, timeout))


class VirtualClock(Clock):
    """Discrete-event clock. ``sleep`` parks the caller until virtual time reaches
    its deadline; an internal advancer jumps time forward to the next deadline
    whenever the event loop has gone idle (every runnable task is waiting on a
    virtual sleep or on I/O that is already resolved in-memory).

    Only use it with in-memory fakes (``FakeBackend``, ``httpx.MockTransport``):
    real network I/O would look "idle" to the advancer.
    """

    def __init__(self, start: float = 0.0, *, idle_spins: int = 25) -> None:
        self._now = start
        self._heap: list[tuple[float, int, asyncio.Future[None]]] = []
        self._seq = itertools.count()
        self._advancer: asyncio.Task[None] | None = None
        self._idle_spins = idle_spins

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        """Manually move time forward, waking every sleeper whose deadline passed."""
        self._now += max(0.0, seconds)
        while self._heap and self._heap[0][0] <= self._now:
            _, _, fut = heapq.heappop(self._heap)
            if not fut.done():
                fut.set_result(None)

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()
        heapq.heappush(self._heap, (self._now + seconds, next(self._seq), fut))
        self._ensure_advancer(loop)
        await fut

    async def wait_for(self, aw: Awaitable[T], timeout: float | None) -> T:
        if timeout is None:
            return await aw
        task = asyncio.ensure_future(aw)
        timer = asyncio.ensure_future(self.sleep(timeout))
        try:
            done, _ = await asyncio.wait(
                {task, timer}, return_when=asyncio.FIRST_COMPLETED
            )
        except BaseException:
            task.cancel()
            timer.cancel()
            raise
        if task in done:
            timer.cancel()
            return task.result()
        task.cancel()
        try:
            await task
        except BaseException:  # noqa: BLE001 - the cancelled task's outcome is moot
            pass
        raise TimeoutError()

    def _ensure_advancer(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._advancer is None or self._advancer.done():
            self._advancer = loop.create_task(self._advance_when_idle())

    async def _advance_when_idle(self) -> None:
        while True:
            for _ in range(self._idle_spins):
                await asyncio.sleep(0)
            # Drop sleepers that were cancelled while we spun.
            while self._heap and self._heap[0][2].done():
                heapq.heappop(self._heap)
            if not self._heap:
                return
            deadline, _, fut = heapq.heappop(self._heap)
            self._now = max(self._now, deadline)
            fut.set_result(None)


__all__ = ["Clock", "VirtualClock"]

"""Clocks for the voice engine.

Everything time-related in :mod:`kairo.voice` goes through a :class:`Clock`, so
the same engine runs in real time on a laptop and in *virtual* time in tests.

``VirtualClock`` only moves when :meth:`VirtualClock.advance` is called (the
fake audio source does this once per 20 ms frame). Sleepers wake in deadline
order, and after each wake-up the clock lets the event loop *settle* (run all
ready callbacks a bounded number of rounds) so a simulation is deterministic.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import time
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """Monotonic milliseconds plus async sleeping on that time base."""

    def now_ms(self) -> float: ...

    async def sleep(self, ms: float) -> None: ...

    async def sleep_until(self, t_ms: float) -> None: ...


class RealClock:
    """Wall-clock time from :func:`time.perf_counter`."""

    def now_ms(self) -> float:
        return time.perf_counter() * 1000.0

    async def sleep(self, ms: float) -> None:
        await asyncio.sleep(max(0.0, ms) / 1000.0)

    async def sleep_until(self, t_ms: float) -> None:
        await self.sleep(t_ms - self.now_ms())


class VirtualClock:
    """A manually advanced clock for deterministic simulations.

    Args:
        start_ms: Initial time.
        settle_rounds: Event-loop rounds to run after every wake-up so chains of
            dependent tasks (queue -> consumer -> sink) finish before time
            moves on.
    """

    def __init__(self, start_ms: float = 0.0, *, settle_rounds: int = 40) -> None:
        self._now = float(start_ms)
        self._settle_rounds = settle_rounds
        self._heap: list[tuple[float, int, asyncio.Future[None]]] = []
        self._seq = itertools.count()

    def now_ms(self) -> float:
        return self._now

    async def sleep(self, ms: float) -> None:
        await self.sleep_until(self._now + max(0.0, ms))

    async def sleep_until(self, t_ms: float) -> None:
        if t_ms <= self._now:
            await asyncio.sleep(0)
            return
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(self._heap, (t_ms, next(self._seq), fut))
        await fut

    @property
    def pending_sleepers(self) -> int:
        return sum(1 for _, _, f in self._heap if not f.done())

    async def settle(self) -> None:
        """Let ready tasks run (bounded, deterministic)."""
        for _ in range(self._settle_rounds):
            await asyncio.sleep(0)

    async def advance(self, ms: float) -> None:
        """Move time forward by ``ms``, waking sleepers in deadline order."""
        target = self._now + max(0.0, ms)
        while self._heap and self._heap[0][0] <= target:
            deadline, _, fut = heapq.heappop(self._heap)
            if fut.done():
                continue
            self._now = max(self._now, deadline)
            fut.set_result(None)
            await self.settle()
        self._now = target
        await self.settle()

    async def advance_to(self, t_ms: float) -> None:
        await self.advance(t_ms - self._now)


class JumpClock:
    """Virtual time that jumps straight to every deadline (no waiting).

    Used by ``build_voice(fake=True)`` when nothing drives a ``VirtualClock``:
    speech "plays" instantly while timestamps stay realistic.
    """

    def __init__(self, start_ms: float = 0.0) -> None:
        self._now = float(start_ms)

    def now_ms(self) -> float:
        return self._now

    async def sleep(self, ms: float) -> None:
        await self.sleep_until(self._now + max(0.0, ms))

    async def sleep_until(self, t_ms: float) -> None:
        self._now = max(self._now, t_ms)
        await asyncio.sleep(0)


__all__ = ["Clock", "JumpClock", "RealClock", "VirtualClock"]

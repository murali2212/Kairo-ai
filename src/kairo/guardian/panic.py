"""The panic switch: one call stops everything.

``panic()`` sets the halted flag *first* (so concurrent ``authorize`` calls
block immediately), then runs every registered callback. A failing
callback is logged and never stops the others. Callbacks that return a
coroutine are scheduled on the running event loop when there is one.
"""

from __future__ import annotations

import inspect
import logging
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

PanicCallback = Callable[[], Any]


class PanicSwitch:
    """Thread-safe halted flag with isolated callbacks."""

    def __init__(self) -> None:
        self._halted = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[PanicCallback] = []
        self.failures = 0

    @property
    def is_halted(self) -> bool:
        return self._halted.is_set()

    def on_panic(self, callback: PanicCallback) -> Callable[[], None]:
        """Register *callback*; returns a function that unregisters it."""
        with self._lock:
            self._callbacks.append(callback)

        def unregister() -> None:
            with self._lock:
                if callback in self._callbacks:
                    self._callbacks.remove(callback)

        return unregister

    def panic(self) -> int:
        """Halt and fire callbacks. Returns how many callbacks failed."""
        self._halted.set()
        with self._lock:
            callbacks = list(self._callbacks)
        failed = 0
        for cb in callbacks:
            try:
                result = cb()
                if inspect.isawaitable(result):
                    _schedule(result)
            except Exception:  # noqa: BLE001 - one bad callback must not stop the rest
                failed += 1
                logger.exception("panic callback %r failed", cb)
        with self._lock:
            self.failures += failed
        return failed

    def resume(self) -> None:
        self._halted.clear()


def _schedule(awaitable: Any) -> None:
    import asyncio

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        task = loop.create_task(_guard(awaitable))
        _PENDING.add(task)
        task.add_done_callback(_PENDING.discard)
        return
    if inspect.iscoroutine(awaitable):
        awaitable.close()
    logger.warning("async panic callback skipped: no running event loop")


async def _guard(awaitable: Any) -> None:
    try:
        await awaitable
    except Exception:  # noqa: BLE001
        logger.exception("async panic callback failed")


_PENDING: set[Any] = set()  # strong refs to running callback tasks

__all__ = ["PanicCallback", "PanicSwitch"]

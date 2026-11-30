"""Async publish/subscribe event bus for the Kairo assistant.

Design
------
* Topics are :class:`~kairo.assistant.contracts.Topic` members or plain strings
  (``"voice.level"``, ``"overlay.done"``). ``"*"`` subscribes to everything.
* Every subscription owns a bounded queue. Handler subscriptions get one worker
  task each, so a slow or failing handler never blocks the publisher or other
  subscribers (error isolation) and events reach each subscriber in publish
  order (ordering per topic, and in fact per subscriber).
* :class:`Stream` subscriptions are pulled by a consumer (IPC clients).
* Back-pressure: when a queue is full, the oldest *droppable* event
  (``brain.token``, ``ui.orb_state``, ``voice.partial``, ``voice.level``) is
  dropped. Critical events (confirmations, panic, actions, answers, tasks...)
  are never dropped; the queue grows past its bound instead.
* ``publish`` is synchronous and cheap, and its return value is awaitable, so
  it works both as ``bus.publish(t, p)`` and ``await bus.publish(t, p)``.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable, Mapping

from kairo.assistant.contracts import Topic

logger = logging.getLogger(__name__)

WILDCARD = "*"

DROPPABLE_TOPICS: frozenset[str] = frozenset(
    {Topic.TOKEN.value, Topic.ORB_STATE.value, Topic.PARTIAL.value, "voice.level"}
)
"""High-rate, superseded-by-the-next-one topics that may be dropped under pressure."""

Handler = Callable[[str, Mapping[str, Any]], Awaitable[None] | None]
TopicLike = Topic | str


def topic_key(topic: TopicLike) -> str:
    """Normalise a topic (enum or string) to its string key."""
    return topic.value if isinstance(topic, Topic) else str(topic)


@dataclass(slots=True)
class BusMetrics:
    """Counters for observability and the health report."""

    published: Counter[str] = field(default_factory=Counter)
    delivered: int = 0
    dropped: Counter[str] = field(default_factory=Counter)
    handler_errors: int = 0
    overflowed: int = 0  # critical events queued beyond the bound
    max_depth: int = 0

    def snapshot(self) -> dict[str, Any]:
        return {
            "published": sum(self.published.values()),
            "delivered": self.delivered,
            "dropped": sum(self.dropped.values()),
            "dropped_by_topic": dict(self.dropped),
            "handler_errors": self.handler_errors,
            "overflowed": self.overflowed,
            "max_depth": self.max_depth,
        }


class _Receipt:
    """Return value of :meth:`EventBus.publish`: awaitable no-op."""

    __slots__ = ("subscribers",)

    def __init__(self, subscribers: int) -> None:
        self.subscribers = subscribers

    def __await__(self):  # type: ignore[no-untyped-def]
        return
        yield  # pragma: no cover - makes this a generator


class _Queue:
    """Bounded deque with the drop-oldest-droppable policy."""

    __slots__ = ("_items", "_maxsize", "_ready", "_metrics")

    def __init__(self, maxsize: int, metrics: BusMetrics) -> None:
        self._items: deque[tuple[str, Mapping[str, Any]]] = deque()
        self._maxsize = max(1, maxsize)
        self._ready = asyncio.Event()
        self._metrics = metrics

    def __len__(self) -> int:
        return len(self._items)

    def put(self, topic: str, payload: Mapping[str, Any]) -> None:
        if len(self._items) >= self._maxsize and not self._make_room(topic):
            return
        self._items.append((topic, payload))
        depth = len(self._items)
        if depth > self._metrics.max_depth:
            self._metrics.max_depth = depth
        self._ready.set()

    def _make_room(self, topic: str) -> bool:
        """Free one slot. Returns False if the new event itself is dropped.

        Prefer dropping the oldest event of the same droppable topic (it is
        superseded by the new one), then the oldest droppable of any topic.
        """
        for same_topic_only in (True, False):
            for i, (queued, _) in enumerate(self._items):
                if queued in DROPPABLE_TOPICS and (
                    queued == topic or not same_topic_only
                ):
                    del self._items[i]
                    self._metrics.dropped[queued] += 1
                    return True
        if topic in (Topic.TOKEN.value, Topic.PARTIAL.value, "voice.level"):
            self._metrics.dropped[topic] += 1
            return False
        # Critical (or a state transition): never dropped, exceed the bound.
        self._metrics.overflowed += 1
        return True

    async def get(self) -> tuple[str, Mapping[str, Any]]:
        while not self._items:
            self._ready.clear()
            await self._ready.wait()
        return self._items.popleft()

    def get_nowait(self) -> tuple[str, Mapping[str, Any]] | None:
        return self._items.popleft() if self._items else None


class Subscription:
    """A registered interest in some topics."""

    def __init__(
        self,
        bus: "EventBus",
        topics: frozenset[str],
        maxsize: int,
        name: str,
    ) -> None:
        self.bus = bus
        self.topics = topics
        self.name = name
        self.queue = _Queue(maxsize, bus.metrics)
        self.closed = False

    def matches(self, topic: str) -> bool:
        return WILDCARD in self.topics or topic in self.topics

    def close(self) -> None:
        """Stop receiving events."""
        self.bus._remove(self)


class Stream(Subscription):
    """Pull-based subscription: ``async for topic, payload in stream``."""

    def __aiter__(self) -> "Stream":
        return self

    async def __anext__(self) -> tuple[str, Mapping[str, Any]]:
        if self.closed and not len(self.queue):
            raise StopAsyncIteration
        item = await self.queue.get()
        self.bus.metrics.delivered += 1
        return item

    async def get(self, timeout: float | None = None) -> tuple[str, Mapping[str, Any]]:
        """Next event, optionally with a timeout (raises ``TimeoutError``)."""
        item = await asyncio.wait_for(self.queue.get(), timeout)
        self.bus.metrics.delivered += 1
        return item


class _HandlerSubscription(Subscription):
    def __init__(
        self,
        bus: "EventBus",
        topics: frozenset[str],
        maxsize: int,
        name: str,
        handler: Handler,
    ) -> None:
        super().__init__(bus, topics, maxsize, name)
        self.handler = handler
        self.task: asyncio.Task[None] | None = None
        self.busy = False

    def ensure_worker(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(
                self._run(), name=f"bus:{self.name}"
            )

    async def _run(self) -> None:
        while not self.closed:
            topic, payload = await self.queue.get()
            self.busy = True
            try:
                out = self.handler(topic, payload)
                if inspect.isawaitable(out):
                    await out
                self.bus.metrics.delivered += 1
            except asyncio.CancelledError:
                raise
            except Exception:
                self.bus.metrics.handler_errors += 1
                logger.exception("bus handler %s failed on %s", self.name, topic)
            finally:
                self.busy = False

    @property
    def idle(self) -> bool:
        return not self.busy and not len(self.queue)


class EventBus:
    """In-process async event bus (see module docstring)."""

    def __init__(self, *, queue_size: int = 1024, stream_queue_size: int = 256) -> None:
        self.metrics = BusMetrics()
        self._subs: list[Subscription] = []
        self._queue_size = queue_size
        self._stream_queue_size = stream_queue_size

    # -- subscribing -----------------------------------------------------
    def subscribe(
        self,
        topics: TopicLike | Iterable[TopicLike],
        handler: Handler,
        *,
        name: str = "",
        maxsize: int | None = None,
    ) -> Subscription:
        """Call ``handler(topic, payload)`` (sync or async) for matching events."""
        keys = self._keys(topics)
        sub = _HandlerSubscription(
            self,
            keys,
            maxsize or self._queue_size,
            name or getattr(handler, "__qualname__", "handler"),
            handler,
        )
        self._subs.append(sub)
        return sub

    def stream(
        self,
        topics: TopicLike | Iterable[TopicLike] = WILDCARD,
        *,
        maxsize: int | None = None,
        name: str = "stream",
    ) -> Stream:
        """Open a pull-based, bounded subscription (for UI clients)."""
        sub = Stream(self, self._keys(topics), maxsize or self._stream_queue_size, name)
        self._subs.append(sub)
        return sub

    @staticmethod
    def _keys(topics: TopicLike | Iterable[TopicLike]) -> frozenset[str]:
        if isinstance(topics, (Topic, str)):
            return frozenset({topic_key(topics)})
        return frozenset(topic_key(t) for t in topics)

    def _remove(self, sub: Subscription) -> None:
        sub.closed = True
        if sub in self._subs:
            self._subs.remove(sub)
        if isinstance(sub, _HandlerSubscription) and sub.task is not None:
            sub.task.cancel()
        sub.queue._ready.set()

    # -- publishing ------------------------------------------------------
    def publish(
        self, topic: TopicLike, payload: Mapping[str, Any] | None = None
    ) -> _Receipt:
        """Queue ``payload`` for every matching subscriber. Never blocks."""
        key = topic_key(topic)
        data: Mapping[str, Any] = payload if payload is not None else {}
        self.metrics.published[key] += 1
        count = 0
        try:
            loop_running = asyncio.get_running_loop() is not None
        except RuntimeError:
            loop_running = False
        for sub in tuple(self._subs):
            if not sub.matches(key):
                continue
            sub.queue.put(key, data)
            count += 1
            if loop_running and isinstance(sub, _HandlerSubscription):
                sub.ensure_worker()
        return _Receipt(count)

    def start(self) -> None:
        """Start workers for handlers that received events before the loop ran."""
        for sub in self._subs:
            if isinstance(sub, _HandlerSubscription) and len(sub.queue):
                sub.ensure_worker()

    async def drain(self, timeout: float = 2.0) -> None:
        """Wait until every handler queue is empty and idle (tests, shutdown)."""
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            pending = [
                s
                for s in self._subs
                if isinstance(s, _HandlerSubscription) and not s.idle
            ]
            if not pending:
                return
            for s in pending:
                s.ensure_worker()
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError(f"bus did not drain: {[s.name for s in pending]}")
            await asyncio.sleep(0)

    async def close(self) -> None:
        """Cancel all workers and drop all subscriptions."""
        tasks = []
        for sub in tuple(self._subs):
            if isinstance(sub, _HandlerSubscription) and sub.task is not None:
                tasks.append(sub.task)
            self._remove(sub)
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)


__all__ = [
    "BusMetrics",
    "DROPPABLE_TOPICS",
    "EventBus",
    "Handler",
    "Stream",
    "Subscription",
    "WILDCARD",
    "topic_key",
]

"""Publishing voice events onto the assistant bus."""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any, Awaitable, Callable, Mapping

from kairo.assistant.contracts import Topic
from kairo.voice.clock import Clock

logger = logging.getLogger(__name__)

PublishFn = Callable[[Any, Mapping[str, Any]], Awaitable[Any] | Any]
LEVEL_INTERVAL_MS = 1000.0 / 30.0
PROFILE_TOPIC = "voice.profile_changed"  # not in Topic yet; see report


class VoicePublisher:
    """Wraps an injected ``publish(topic, payload)``; never raises, never blocks.

    The audio level is throttled to at most 30 Hz.
    """

    def __init__(self, publish: PublishFn | None, clock: Clock) -> None:
        self._publish = publish
        self._clock = clock
        self._last_level_ms = float("-inf")
        self._tasks: set[asyncio.Task[Any]] = set()
        self.history: list[tuple[float, str, dict[str, Any]]] = []
        self.keep_history = False

    def emit(self, topic: Topic | str, payload: Mapping[str, Any]) -> None:
        key = topic.value if isinstance(topic, Topic) else str(topic)
        data = dict(payload)
        if self.keep_history:
            self.history.append((self._clock.now_ms(), key, data))
        if self._publish is None:
            return
        try:
            out = self._publish(topic, data)
        except Exception:
            logger.exception("voice publish failed for %s", key)
            return
        if inspect.isawaitable(out):
            task = asyncio.ensure_future(out)
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    def level(self, value: float) -> bool:
        """Publish ``Topic.VOICE_LEVEL``; returns False when throttled."""
        now = self._clock.now_ms()
        if now - self._last_level_ms < LEVEL_INTERVAL_MS - 1e-6:
            return False
        self._last_level_ms = now
        self.emit(Topic.VOICE_LEVEL, {"level": round(min(1.0, max(0.0, value)), 3)})
        return True

    def topics(self, key: str) -> list[dict[str, Any]]:
        return [p for _, k, p in self.history if k == key]


__all__ = ["LEVEL_INTERVAL_MS", "PROFILE_TOPIC", "PublishFn", "VoicePublisher"]

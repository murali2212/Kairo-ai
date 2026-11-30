"""Serialized speech output on top of :class:`VoiceEngine.speak`.

Only one utterance plays at a time: replies, streamed answers, confirmation
prompts and task announcements queue behind each other instead of talking
over each other. A :class:`SpeechStream` feeds LLM tokens to the voice
engine's async-iterator ``speak()`` as they arrive.
"""

from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator, Callable

from kairo.assistant.interfaces import VoiceEngine

logger = logging.getLogger(__name__)

_END = object()


def raise_if_cancelling() -> None:
    """Re-raise a cancellation that an awaited child task swallowed.

    asyncio gotcha: when a task is cancelled while awaiting another task, the
    cancel is forwarded to that child. If the child swallows it (a voice engine
    returning normally from an interrupted ``speak()``), the parent resumes as
    if nothing happened and the cancel is lost. ``Task.cancelling()`` still
    records the request, so check it after such awaits.
    """
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError


class SpeechStream:
    """One streamed utterance. ``feed()`` text, then ``close()`` and ``wait()``."""

    def __init__(self, speaker: "Speaker") -> None:
        self._speaker = speaker
        self._queue: asyncio.Queue[object] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self.fed = ""
        self.closed = False
        self.on_first_feed: Callable[[], None] | None = None

    def feed(self, text: str) -> None:
        if self.closed or not text:
            return
        if self._task is None:
            if self.on_first_feed is not None:
                self.on_first_feed()
            self._task = asyncio.get_running_loop().create_task(
                self._speaker._play(self._iter())
            )
        self.fed += text
        self._queue.put_nowait(text)

    async def _iter(self) -> AsyncIterator[str]:
        while True:
            item = await self._queue.get()
            if item is _END:
                return
            yield str(item)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._queue.put_nowait(_END)

    async def wait(self) -> None:
        """Close and wait until playback has finished or was interrupted."""
        self.close()
        if self._task is not None:
            try:
                await self._task
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("speech stream failed")
            raise_if_cancelling()

    def cancel(self) -> None:
        self.close()
        if self._task is not None and not self._task.done():
            self._task.cancel()

    @property
    def started(self) -> bool:
        return self._task is not None


class Speaker:
    """Serializes all speech through one voice engine."""

    def __init__(
        self,
        voice: VoiceEngine,
        *,
        on_speaking: Callable[[bool], None] | None = None,
    ) -> None:
        self.voice = voice
        self._lock = asyncio.Lock()
        self._on_speaking = on_speaking
        self.utterances = 0

    async def _play(self, text: AsyncIterator[str] | str) -> None:
        async with self._lock:
            self.utterances += 1
            if self._on_speaking is not None:
                self._on_speaking(True)
            try:
                await self.voice.speak(text)
            finally:
                if self._on_speaking is not None:
                    self._on_speaking(False)

    async def say(self, text: str) -> None:
        """Speak a complete sentence (queued behind anything already playing)."""
        if not text.strip():
            return
        try:
            await self._play(text)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("speak failed")
        raise_if_cancelling()

    def say_soon(self, text: str) -> asyncio.Task[None]:
        """Fire-and-forget :meth:`say` (acknowledgements)."""
        return asyncio.get_running_loop().create_task(self.say(text))

    def stream(self) -> SpeechStream:
        return SpeechStream(self)

    async def interrupt(self) -> None:
        try:
            await self.voice.interrupt()
        except Exception:
            logger.exception("voice.interrupt failed")


__all__ = ["SpeechStream", "Speaker"]

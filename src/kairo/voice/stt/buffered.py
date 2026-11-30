"""Base for non-streaming recognisers: buffer the turn, decode on finish.

Optionally decodes the growing buffer every ``partial_interval_ms`` to give
interim partials (useful for fast local models such as Moonshine).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Awaitable, Callable, Sequence

import numpy as np

from kairo.assistant.contracts import Word
from kairo.voice.audio.frames import SAMPLE_RATE, AudioFrame
from kairo.voice.clock import Clock
from kairo.voice.stt.base import ResultStream, STTError

logger = logging.getLogger(__name__)

# (float32 16 kHz audio) -> (text, words relative to buffer start in ms)
Decoder = Callable[[np.ndarray], Awaitable[tuple[str, Sequence[Word]]]]


class BufferedSession:
    def __init__(
        self,
        decode: Decoder,
        *,
        turn_id: str,
        t0_ms: float,
        clock: Clock,
        partial_interval_ms: float = 0.0,
    ) -> None:
        self._decode = decode
        self._t0 = t0_ms
        self._clock = clock
        self._interval = partial_interval_ms
        self._chunks: list[np.ndarray] = []
        self._results = ResultStream(turn_id)
        self._busy = False
        self._last_partial_ms = 0.0
        self._fed_ms = 0.0
        self._closed = False
        self._task: asyncio.Task[Any] | None = None

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._results.__aiter__()

    def audio(self) -> np.ndarray:
        if not self._chunks:
            return np.zeros(0, np.float32)
        return np.concatenate(self._chunks)

    async def feed(self, frame: AudioFrame) -> None:
        if self._closed:
            return
        self._chunks.append(frame.as_float())
        self._fed_ms += frame.duration_ms
        if (
            self._interval > 0
            and not self._busy
            and self._fed_ms - self._last_partial_ms >= self._interval
        ):
            self._last_partial_ms = self._fed_ms
            self._busy = True
            self._task = asyncio.ensure_future(self._run(final=False))

    async def finish(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = asyncio.ensure_future(self._run(final=True))

    async def _run(self, *, final: bool) -> None:
        try:
            text, words = await self._decode(self.audio())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if final:
                self._results.fail(
                    exc if isinstance(exc, STTError) else STTError(str(exc))
                )
            else:
                logger.debug("interim decode failed: %s", exc)
            return
        finally:
            self._busy = False
        shifted = [
            Word(w.text, w.start_ms + self._t0, w.end_ms + self._t0, w.confidence)
            for w in words
        ]
        if final:
            self._results.final(text, shifted)
        elif not self._closed:
            self._results.partial(text, shifted)

    async def close(self) -> None:
        self._closed = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._results.end()


def duration_ms(audio: np.ndarray) -> float:
    return 1000.0 * len(audio) / SAMPLE_RATE


__all__ = ["BufferedSession", "Decoder", "duration_ms"]

"""TTS session protocol: text chunks in, audio + word timings out.

Word timings in :class:`TTSChunk` are milliseconds from the start of the
session's audio (the first sample of the utterance), regardless of provider.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import AsyncIterator, Protocol, runtime_checkable

import numpy as np

from kairo.assistant.contracts import Word


class TTSError(RuntimeError):
    """Provider failure (network, auth, protocol)."""


@dataclass(slots=True)
class TTSChunk:
    audio: np.ndarray  # int16 mono (may be empty when only timings arrive)
    sample_rate: int
    words: tuple[Word, ...] = field(default_factory=tuple)

    @property
    def duration_ms(self) -> float:
        return 1000.0 * len(self.audio) / self.sample_rate


@runtime_checkable
class TTSSession(Protocol):
    async def send_text(self, text: str) -> None: ...

    async def end_input(self) -> None:
        """No more text; iteration ends after the remaining audio."""

    async def cancel(self) -> None: ...

    def __aiter__(self) -> AsyncIterator[TTSChunk]: ...


@runtime_checkable
class TTSProvider(Protocol):
    name: str
    sample_rate: int

    @property
    def voice_key(self) -> str:
        """Identifies provider+voice for the clip cache."""

    async def open(self) -> TTSSession: ...


_END = object()


class ChunkStream:
    """Queue-backed iterator of :class:`TTSChunk` used by sessions."""

    def __init__(self) -> None:
        self._q: asyncio.Queue[object] = asyncio.Queue()
        self.ended = False
        self.samples = 0  # audio emitted so far (offset for timings)

    def audio(self, pcm: np.ndarray, rate: int, words: tuple[Word, ...] = ()) -> None:
        if self.ended:
            return
        self._q.put_nowait(TTSChunk(np.asarray(pcm, np.int16), rate, words))
        self.samples += len(pcm)

    def words(self, words: tuple[Word, ...], rate: int) -> None:
        if words and not self.ended:
            self._q.put_nowait(TTSChunk(np.zeros(0, np.int16), rate, words))

    def offset_ms(self, rate: int) -> float:
        return 1000.0 * self.samples / rate

    def fail(self, exc: BaseException) -> None:
        if not self.ended:
            self._q.put_nowait(exc)
            self.end()

    def end(self) -> None:
        if not self.ended:
            self.ended = True
            self._q.put_nowait(_END)

    async def __aiter__(self) -> AsyncIterator[TTSChunk]:
        while True:
            item = await self._q.get()
            if item is _END:
                return
            if isinstance(item, BaseException):
                raise item
            assert isinstance(item, TTSChunk)
            yield item


__all__ = ["ChunkStream", "TTSChunk", "TTSError", "TTSProvider", "TTSSession"]

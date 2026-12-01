"""STT session protocol and shared helpers.

A session is opened per user turn. Feed 20 ms frames with :meth:`feed`; iterate
the session for :class:`~kairo.assistant.contracts.Transcript` updates:
any number of partials (``is_final=False``, accumulated text so far) and,
after :meth:`finish`, exactly one final, then iteration ends.
"""

from __future__ import annotations

import asyncio
from typing import AsyncIterator, Protocol, Sequence, runtime_checkable

from kairo.assistant.contracts import Transcript, Word
from kairo.voice.audio.frames import AudioFrame


class STTError(RuntimeError):
    """Provider failure (network, auth, protocol)."""


@runtime_checkable
class STTSession(Protocol):
    async def feed(self, frame: AudioFrame) -> None: ...

    async def finish(self) -> None:
        """No more audio; the final transcript follows."""

    async def close(self) -> None:
        """Abort (barge-in discarded, engine stopping)."""

    def __aiter__(self) -> AsyncIterator[Transcript]: ...


@runtime_checkable
class STTProvider(Protocol):
    name: str
    streaming: bool  # emits partials while audio arrives

    async def open(self, *, turn_id: str, t0_ms: float) -> STTSession: ...


_END = object()


class ResultStream:
    """Queue-backed async iterator used by every session implementation."""

    def __init__(self, turn_id: str) -> None:
        self.turn_id = turn_id
        self._q: asyncio.Queue[object] = asyncio.Queue()
        self._ended = False
        self.final_sent = False
        self.last_text = ""

    def partial(
        self, text: str, words: Sequence[Word], *, confidence: float = 1.0
    ) -> None:
        text = " ".join(text.split())
        if self._ended or self.final_sent or not text or text == self.last_text:
            return
        self.last_text = text
        self._q.put_nowait(_transcript(self.turn_id, text, words, False, confidence))

    def final(
        self, text: str, words: Sequence[Word], *, confidence: float = 1.0
    ) -> None:
        if self._ended or self.final_sent:
            return
        self.final_sent = True
        text = " ".join(text.split())
        self._q.put_nowait(_transcript(self.turn_id, text, words, True, confidence))
        self.end()

    def fail(self, exc: BaseException) -> None:
        if not self._ended:
            self._q.put_nowait(exc)
            self.end()

    def end(self) -> None:
        if not self._ended:
            self._ended = True
            self._q.put_nowait(_END)

    async def __aiter__(self) -> AsyncIterator[Transcript]:
        while True:
            item = await self._q.get()
            if item is _END:
                return
            if isinstance(item, BaseException):
                raise item
            assert isinstance(item, Transcript)
            yield item


def _transcript(
    turn_id: str, text: str, words: Sequence[Word], final: bool, confidence: float
) -> Transcript:
    w = tuple(words)
    return Transcript(
        text=text,
        is_final=final,
        confidence=confidence,
        words=w,
        started_ms=w[0].start_ms if w else 0.0,
        ended_ms=w[-1].end_ms if w else 0.0,
        turn_id=turn_id,
    )


def spread_words(
    text: str, start_ms: float, end_ms: float, conf: float = 1.0
) -> list[Word]:
    """Estimate word timings by spreading a segment's span over its words,
    weighted by character length."""
    tokens = text.split()
    if not tokens:
        return []
    weights = [len(t) + 1 for t in tokens]
    total = float(sum(weights))
    span = max(0.0, end_ms - start_ms)
    out: list[Word] = []
    t = start_ms
    for tok, w in zip(tokens, weights):
        d = span * w / total
        out.append(Word(tok, t, t + d, conf))
        t += d
    return out


__all__ = ["ResultStream", "STTError", "STTProvider", "STTSession", "spread_words"]

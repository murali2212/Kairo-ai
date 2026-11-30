"""Word timing helpers for TTS providers."""

from __future__ import annotations

from typing import Sequence

import numpy as np

from kairo.assistant.contracts import Word
from kairo.voice.audio.frames import to_float32


def voiced_span(
    audio: np.ndarray, rate: int, *, threshold: float = 0.01
) -> tuple[float, float]:
    """(start_ms, end_ms) of the audio above ``threshold`` (10 ms windows)."""
    x = np.abs(to_float32(np.asarray(audio)))
    n = len(x)
    if n == 0:
        return 0.0, 0.0
    win = max(1, rate // 100)
    m = n // win
    if m == 0:
        return 0.0, 1000.0 * n / rate
    env = x[: m * win].reshape(m, win).max(axis=1)
    idx = np.nonzero(env > threshold)[0]
    if len(idx) == 0:
        return 0.0, 1000.0 * n / rate
    return 1000.0 * idx[0] * win / rate, 1000.0 * min(n, (idx[-1] + 1) * win) / rate


def estimate_words(
    text: str, audio: np.ndarray, rate: int, offset_ms: float = 0.0
) -> tuple[Word, ...]:
    """Spread the words of ``text`` over the voiced part of ``audio``
    (weighted by characters); used when the provider gives no timings."""
    tokens = text.split()
    if not tokens:
        return ()
    start, end = voiced_span(audio, rate)
    weights = [len(t) + 1 for t in tokens]
    total = float(sum(weights))
    out: list[Word] = []
    t = start
    for tok, w in zip(tokens, weights):
        d = (end - start) * w / total
        out.append(Word(tok, offset_ms + t, offset_ms + t + d, 0.5))
        t += d
    return tuple(out)


class CharAligner:
    """Turn per-character timings (ElevenLabs alignment) into words.

    Characters can arrive split across audio chunks; words are emitted when a
    whitespace closes them (or on :meth:`flush`).
    """

    def __init__(self) -> None:
        self._chars: list[tuple[str, float, float]] = []

    def add(
        self,
        chars: Sequence[str],
        starts: Sequence[float],
        durs: Sequence[float],
        offset_ms: float,
    ) -> tuple[Word, ...]:
        for c, s, d in zip(chars, starts, durs):
            self._chars.append(
                (c, offset_ms + float(s), offset_ms + float(s) + float(d))
            )
        return self._drain(final=False)

    def flush(self) -> tuple[Word, ...]:
        return self._drain(final=True)

    def _drain(self, *, final: bool) -> tuple[Word, ...]:
        words: list[Word] = []
        cur: list[tuple[str, float, float]] = []
        consumed = 0
        for i, item in enumerate(self._chars):
            if item[0].isspace():
                if cur:
                    words.append(_word(cur))
                    cur = []
                consumed = i + 1
            else:
                cur.append(item)
        if final and cur:
            words.append(_word(cur))
            consumed = len(self._chars)
        self._chars = self._chars[consumed:]
        return tuple(words)


def _word(chars: list[tuple[str, float, float]]) -> Word:
    return Word("".join(c for c, _, _ in chars), chars[0][1], chars[-1][2])


__all__ = ["CharAligner", "estimate_words", "voiced_span"]

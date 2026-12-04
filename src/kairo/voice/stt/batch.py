"""Wrap any :class:`kairo.speech.SpeechBackend` (e.g. faster-whisper) as a
turn-level STT: buffer the turn, transcribe once in a worker thread."""

from __future__ import annotations

import asyncio
import threading
from typing import Any, Sequence

import numpy as np

from kairo.assistant.contracts import Word
from kairo.voice.audio.frames import SAMPLE_RATE
from kairo.voice.audio.wav import encode_wav
from kairo.voice.clock import Clock, RealClock
from kairo.voice.stt.base import spread_words
from kairo.voice.stt.buffered import BufferedSession


class SpeechBackendSTT:
    """``backend`` follows ``kairo.speech._stubs.SpeechBackend``."""

    streaming = False

    def __init__(
        self,
        backend: Any,
        *,
        language: str | None = "en",
        hotwords: str | None = "Kairo",
        clock: Clock | None = None,
    ) -> None:
        self.backend = backend
        self.name = f"batch:{getattr(backend, 'backend_id', type(backend).__name__)}"
        self._language = language
        self._hotwords = (
            hotwords if getattr(backend, "supports_hotwords", False) else None
        )
        self._clock = clock or RealClock()

    def prewarm(self) -> None:
        """Load the model in the background so the first turn is not kept waiting."""
        load = getattr(self.backend, "_ensure_model", None)
        if callable(load):
            threading.Thread(target=load, daemon=True).start()

    async def transcribe(self, audio: np.ndarray) -> tuple[str, Sequence[Word]]:
        if len(audio) == 0:
            return "", []
        wav = encode_wav(audio, SAMPLE_RATE)
        result = await asyncio.to_thread(
            self.backend.transcribe,
            wav,
            format="wav",
            language=self._language,
            hotwords=self._hotwords,
        )
        words: list[Word] = []
        for seg in result.segments:
            words.extend(spread_words(seg.text, 1000.0 * seg.start, 1000.0 * seg.end))
        if not words and result.text:
            words = spread_words(result.text, 0.0, 1000.0 * len(audio) / SAMPLE_RATE)
        return result.text.strip(), words

    async def open(self, *, turn_id: str, t0_ms: float) -> BufferedSession:
        return BufferedSession(
            self.transcribe, turn_id=turn_id, t0_ms=t0_ms, clock=self._clock
        )


def faster_whisper_stt(
    *,
    model_size: str = "base",
    device: str = "auto",
    compute_type: str = "int8",
    initial_prompt: str = "",
    **kw: Any,
) -> SpeechBackendSTT:
    """faster-whisper through the platform adapter in :mod:`kairo.speech`."""
    from kairo.speech.faster_whisper import FasterWhisperBackend

    backend = FasterWhisperBackend(
        model_size=model_size, device=device, compute_type=compute_type
    )
    backend.initial_prompt = initial_prompt
    return SpeechBackendSTT(backend, **kw)


__all__ = ["SpeechBackendSTT", "faster_whisper_stt"]

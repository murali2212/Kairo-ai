"""Deterministic TTS for simulations: a tone per word with exact timings."""

from __future__ import annotations

from typing import Any

import numpy as np

from kairo.assistant.contracts import Word
from kairo.voice.clock import Clock
from kairo.voice.tts.base import ChunkStream, TTSError
from kairo.voice.tts.phrase import PhraseSession


class FakeTTS:
    """Each word is ``ms_per_word`` of 220 Hz tone followed by ``gap_ms``
    silence. Audio for a phrase starts ``first_audio_ms`` (virtual time) after
    the phrase is sent and is delivered in ``piece_ms`` pieces."""

    def __init__(
        self,
        *,
        clock: Clock,
        sample_rate: int = 24000,
        ms_per_word: float = 250.0,
        gap_ms: float = 50.0,
        first_audio_ms: float = 80.0,
        piece_ms: float = 100.0,
        fail_opens: int = 0,
        name: str = "fake",
        voice: str = "fake-voice",
    ) -> None:
        self.name = name
        self.sample_rate = sample_rate
        self._clock = clock
        self.ms_per_word = ms_per_word
        self.gap_ms = gap_ms
        self.first_audio_ms = first_audio_ms
        self.piece_ms = piece_ms
        self.fail_opens = fail_opens
        self.voice = voice
        self.sessions: list[PhraseSession] = []
        self.rendered: list[str] = []

    @property
    def voice_key(self) -> str:
        return f"{self.name}:{self.voice}"

    def render(self, text: str) -> tuple[np.ndarray, tuple[Word, ...]]:
        rate = self.sample_rate
        audio: list[np.ndarray] = []
        words: list[Word] = []
        t = 0.0
        n_word = int(rate * self.ms_per_word / 1000)
        n_gap = int(rate * self.gap_ms / 1000)
        tone = (
            0.3 * np.sin(2 * np.pi * 220 * np.arange(n_word) / rate) * 32767
        ).astype(np.int16)
        for w in text.split():
            words.append(Word(w, t, t + self.ms_per_word))
            audio += [tone, np.zeros(n_gap, np.int16)]
            t += self.ms_per_word + self.gap_ms
        return (np.concatenate(audio) if audio else np.zeros(0, np.int16)), tuple(words)

    async def _synth(self, text: str, stream: ChunkStream) -> None:
        self.rendered.append(text)
        await self._clock.sleep(self.first_audio_ms)
        offset = stream.offset_ms(self.sample_rate)
        audio, words = self.render(text)
        shifted = tuple(
            Word(w.text, w.start_ms + offset, w.end_ms + offset) for w in words
        )
        stream.words(shifted, self.sample_rate)
        step = int(self.sample_rate * self.piece_ms / 1000)
        for i in range(0, len(audio), step):
            stream.audio(audio[i : i + step], self.sample_rate)
            if i + step < len(audio):
                await self._clock.sleep(
                    self.piece_ms / 4
                )  # synthesis faster than real time

    async def open(self) -> Any:
        if self.fail_opens > 0:
            self.fail_opens -= 1
            raise TTSError(f"{self.name}: scripted failure")
        s = PhraseSession(self._synth)
        self.sessions.append(s)
        return s


__all__ = ["FakeTTS"]

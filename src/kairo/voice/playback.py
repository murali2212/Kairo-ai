"""Playback queue: paces TTS audio into the sink and knows what was heard."""

from __future__ import annotations

import asyncio
from typing import Callable

import numpy as np

from kairo.assistant.contracts import Word
from kairo.voice.aec import EchoCanceller
from kairo.voice.audio.frames import FRAME_MS, resample, to_int16
from kairo.voice.audio.io import AudioSink
from kairo.voice.clock import Clock
from kairo.voice.tts.base import TTSChunk


class PlaybackQueue:
    """One utterance. Audio is written to the sink in 20 ms frames, keeping at
    most ``lead_ms`` buffered, so :meth:`stop` silences it within one lead.

    Word timings are relative to the utterance's first sample; after a stop
    :meth:`spoken_text` returns only the words that were actually played.
    """

    def __init__(
        self,
        sink: AudioSink,
        clock: Clock,
        *,
        aec: EchoCanceller | None = None,
        lead_ms: float = 40.0,
        on_first_audio: Callable[[], None] | None = None,
    ) -> None:
        self._sink = sink
        self._clock = clock
        self._aec = aec
        self._lead = lead_ms
        self._on_first = on_first_audio
        self._rate = sink.sample_rate
        self._pending = np.zeros(0, np.int16)
        self._words: list[Word] = []
        self._written = 0
        self._played: int | None = None  # set when finished or stopped
        self._input_done = False
        self._stopped = False
        self._wake = asyncio.Event()
        self._stop_evt = asyncio.Event()
        self.first_audio_ms: float | None = None
        self.stopped_at_ms: float | None = None

    # -- feeding ---------------------------------------------------------
    def enqueue(self, chunk: TTSChunk) -> None:
        if self._stopped:
            return
        if len(chunk.audio):
            pcm = to_int16(resample(chunk.audio, chunk.sample_rate, self._rate))
            self._pending = np.concatenate([self._pending, pcm])
        self._words.extend(chunk.words)
        self._wake.set()

    def end_input(self) -> None:
        self._input_done = True
        self._wake.set()

    # -- state -------------------------------------------------------------
    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def started(self) -> bool:
        return self.first_audio_ms is not None

    @property
    def words(self) -> list[Word]:
        return list(self._words)

    def played_ms(self) -> float:
        """Audio of this utterance that reached the speaker so far."""
        if self._played is not None:
            samples = self._played
        else:
            buffered = int(self._sink.buffered_ms() * self._rate / 1000.0)
            samples = max(0, self._written - buffered)
        return 1000.0 * samples / self._rate

    def spoken_text(self) -> str:
        """Words whose midpoint was played (all of them after a natural end)."""
        limit = self.played_ms()
        heard = [w.text for w in self._words if (w.start_ms + w.end_ms) / 2.0 <= limit]
        return " ".join(heard)

    # -- control -------------------------------------------------------------
    def stop(self) -> float:
        """Silence now: flush the sink; returns ms of this utterance played."""
        if self._stopped:
            return self.played_ms()
        self._stopped = True
        self.stopped_at_ms = self._clock.now_ms()
        dropped = self._sink.flush() if self.started else 0
        self._played = max(0, self._written - dropped)
        self._pending = np.zeros(0, np.int16)
        if self._aec is not None:
            self._aec.clear_far()
        self._wake.set()
        self._stop_evt.set()
        return self.played_ms()

    async def play(self) -> None:
        """Run until all audio played (after :meth:`end_input`) or stopped."""
        n = self._rate * FRAME_MS // 1000
        while not self._stopped:
            ready = len(self._pending) >= n or (self._input_done and len(self._pending))
            if ready:
                buffered = self._sink.buffered_ms()
                if buffered > self._lead:
                    await self._sleep(buffered - self._lead)
                    continue
                frame, self._pending = self._pending[:n], self._pending[n:]
                if self._stopped:
                    return
                self._sink.write(frame)
                if self._aec is not None:
                    self._aec.push_far(frame, self._rate)
                self._written += len(frame)
                if self.first_audio_ms is None:
                    self.first_audio_ms = self._clock.now_ms()
                    if self._on_first is not None:
                        self._on_first()
            elif self._input_done:
                remaining = self._sink.buffered_ms()
                if remaining <= 0:
                    self._played = self._written
                    return
                await self._sleep(remaining)
            else:
                self._wake.clear()
                await self._wake.wait()

    async def _sleep(self, ms: float) -> None:
        """Clock sleep that :meth:`stop` cuts short."""
        sleeper = asyncio.ensure_future(self._clock.sleep(ms))
        stopper = asyncio.ensure_future(self._stop_evt.wait())
        await asyncio.wait({sleeper, stopper}, return_when=asyncio.FIRST_COMPLETED)
        for t in (sleeper, stopper):
            if not t.done():
                t.cancel()


__all__ = ["PlaybackQueue"]

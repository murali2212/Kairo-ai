"""Audio source/sink protocols and deterministic fakes.

Real devices live in :mod:`kairo.voice.audio.devices` (``sounddevice``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Protocol, Sequence, runtime_checkable

import numpy as np

from kairo.voice.audio.frames import (
    FRAME_MS,
    SAMPLE_RATE,
    AudioFrame,
    resample,
    split_frames,
    to_int16,
)
from kairo.voice.audio.wav import read_wav
from kairo.voice.clock import Clock, VirtualClock


@runtime_checkable
class AudioSource(Protocol):
    """Microphone-like source of 20 ms, 16 kHz mono int16 frames."""

    sample_rate: int

    def frames(self) -> AsyncIterator[AudioFrame]: ...

    async def close(self) -> None: ...


@runtime_checkable
class AudioSink(Protocol):
    """Speaker-like sink with an internal play buffer.

    ``write`` never blocks; ``flush`` drops everything not yet played and returns
    how many samples were dropped (so callers know exactly what was heard).
    """

    sample_rate: int

    def write(self, samples: np.ndarray) -> None: ...

    def buffered_ms(self) -> float: ...

    def flush(self) -> int: ...

    async def close(self) -> None: ...


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class PlayedBlock:
    start_ms: float
    end_ms: float
    samples: np.ndarray


class FakeAudioSink:
    """Records a timeline of what "played" when, modelling a device buffer.

    A written block starts at ``max(now, end of queued audio)`` and plays in
    real (clock) time; ``flush`` drops blocks not started and truncates the one
    playing now.
    """

    def __init__(self, clock: Clock, *, sample_rate: int = 24000) -> None:
        self.sample_rate = sample_rate
        self._clock = clock
        self.timeline: list[PlayedBlock] = []
        self.flushes: list[tuple[float, int]] = []  # (time, dropped samples)
        self.closed = False

    def _end(self) -> float:
        return self.timeline[-1].end_ms if self.timeline else float("-inf")

    def write(self, samples: np.ndarray) -> None:
        data = to_int16(np.asarray(samples))
        if len(data) == 0:
            return
        start = max(self._clock.now_ms(), self._end())
        dur = 1000.0 * len(data) / self.sample_rate
        self.timeline.append(PlayedBlock(start, start + dur, data.copy()))

    def buffered_ms(self) -> float:
        return max(0.0, self._end() - self._clock.now_ms())

    def flush(self) -> int:
        now = self._clock.now_ms()
        dropped = 0
        kept: list[PlayedBlock] = []
        for b in self.timeline:
            if b.start_ms >= now:
                dropped += len(b.samples)
            elif b.end_ms > now:
                keep = int(round((now - b.start_ms) * self.sample_rate / 1000.0))
                dropped += len(b.samples) - keep
                kept.append(PlayedBlock(b.start_ms, now, b.samples[:keep]))
            else:
                kept.append(b)
        self.timeline = kept
        self.flushes.append((now, dropped))
        return dropped

    async def close(self) -> None:
        self.closed = True

    # -- inspection helpers -------------------------------------------------
    def audio_end_ms(self) -> float:
        """Time the last sample stops playing (``-inf`` if nothing played)."""
        return self._end()

    def is_playing(self, t_ms: float) -> bool:
        return any(b.start_ms <= t_ms < b.end_ms for b in self.timeline)

    def played_samples(self) -> int:
        return sum(len(b.samples) for b in self.timeline)

    def capture(self, t_ms: float, n: int, rate: int = SAMPLE_RATE) -> np.ndarray:
        """What was audible in ``[t_ms, t_ms + n/rate)`` resampled to ``rate``."""
        dur = 1000.0 * n / rate
        out = np.zeros(int(round(dur * self.sample_rate / 1000.0)), np.float32)
        for b in self.timeline:
            if b.end_ms <= t_ms or b.start_ms >= t_ms + dur:
                continue
            src = b.samples.astype(np.float32) / 32768.0
            off = int(round((b.start_ms - t_ms) * self.sample_rate / 1000.0))
            lo, hi = max(0, off), min(len(out), off + len(src))
            if hi > lo:
                out[lo:hi] += src[lo - off : hi - off]
        y = resample(out, self.sample_rate, rate)
        return np.resize(y, n).astype(np.float32)


class FakeAudioSource:
    """Plays a numpy array (or WAV) as a microphone, 20 ms at a time.

    With a :class:`VirtualClock` each frame advances virtual time by 20 ms, so
    the whole engine runs in audio time. Optionally mixes what a sink plays
    back into the "mic" (``echo_gain``) to simulate a laptop speaker.
    """

    def __init__(
        self,
        samples: np.ndarray | Sequence[np.ndarray],
        clock: Clock,
        *,
        sample_rate: int = SAMPLE_RATE,
        tail_silence_ms: float = 0.0,
        echo_sink: FakeAudioSink | None = None,
        echo_gain: float = 0.0,
        echo_delay_ms: float = 0.0,
    ) -> None:
        if not isinstance(samples, np.ndarray):
            samples = np.concatenate([to_int16(np.asarray(s)) for s in samples])
        data = to_int16(np.asarray(samples))
        if sample_rate != SAMPLE_RATE:
            data = resample(data, sample_rate, SAMPLE_RATE)
        if tail_silence_ms > 0:
            pad = np.zeros(int(SAMPLE_RATE * tail_silence_ms / 1000), np.int16)
            data = np.concatenate([data, pad])
        self.sample_rate = SAMPLE_RATE
        self._data = data
        self._clock = clock
        self._echo_sink = echo_sink
        self._echo_gain = echo_gain
        self._echo_delay_ms = echo_delay_ms
        self._closed = False
        self.frames_read = 0

    @classmethod
    def from_wav(cls, path: str | Path, clock: Clock, **kw: object) -> FakeAudioSource:
        samples, rate = read_wav(path)
        return cls(samples, clock, sample_rate=rate, **kw)  # type: ignore[arg-type]

    @property
    def duration_ms(self) -> float:
        return 1000.0 * len(self._data) / SAMPLE_RATE

    async def frames(self) -> AsyncIterator[AudioFrame]:
        t0 = self._clock.now_ms()
        for i, block in enumerate(split_frames(self._data)):
            if self._closed:
                return
            t = t0 + i * FRAME_MS
            if isinstance(self._clock, VirtualClock):
                await self._clock.advance_to(t + FRAME_MS)
            else:
                await self._clock.sleep_until(t + FRAME_MS)
            if self._echo_sink is not None and self._echo_gain > 0:
                echo = self._echo_sink.capture(t - self._echo_delay_ms, len(block))
                mixed = block.astype(np.float32) / 32768.0 + self._echo_gain * echo
                block = to_int16(np.clip(mixed, -1.0, 1.0))
            self.frames_read += 1
            yield AudioFrame(block, SAMPLE_RATE, t)

    async def close(self) -> None:
        self._closed = True


__all__ = [
    "AudioSink",
    "AudioSource",
    "FakeAudioSink",
    "FakeAudioSource",
    "PlayedBlock",
]

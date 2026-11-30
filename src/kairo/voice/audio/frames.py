"""Audio frame type and sample helpers (16 kHz mono internally, 20 ms frames)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

import numpy as np

SAMPLE_RATE = 16000
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 320


@dataclass(frozen=True, slots=True)
class AudioFrame:
    """One block of mono int16 PCM.

    ``t_ms`` is the clock time of the first sample (capture time for input,
    scheduled play time for output when known).
    """

    samples: np.ndarray  # int16, 1-D
    sample_rate: int = SAMPLE_RATE
    t_ms: float = 0.0

    @property
    def duration_ms(self) -> float:
        return 1000.0 * len(self.samples) / self.sample_rate

    def as_float(self) -> np.ndarray:
        return to_float32(self.samples)

    def rms(self) -> float:
        """Root mean square in 0..1 (full scale = 1)."""
        return rms(self.samples)


def to_int16(x: np.ndarray) -> np.ndarray:
    """float [-1, 1] (or int16 passthrough) -> int16."""
    if x.dtype == np.int16:
        return x
    return np.clip(
        np.rint(np.asarray(x, dtype=np.float64) * 32767.0), -32768, 32767
    ).astype(np.int16)


def to_float32(x: np.ndarray) -> np.ndarray:
    if x.dtype == np.int16:
        return x.astype(np.float32) / 32768.0
    return np.asarray(x, dtype=np.float32)


def rms(x: np.ndarray) -> float:
    if len(x) == 0:
        return 0.0
    f = to_float32(x).astype(np.float64)
    return float(np.sqrt(np.mean(f * f)))


def level_from_rms(value: float) -> float:
    """Map RMS to a 0..1 loudness for the orb (-60 dBFS .. -10 dBFS)."""
    if value <= 1e-6:
        return 0.0
    db = 20.0 * np.log10(value)
    return float(min(1.0, max(0.0, (db + 60.0) / 50.0)))


def resample(x: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample int16 or float audio; uses ``soxr`` when installed."""
    if src_rate == dst_rate or len(x) == 0:
        return x
    was_int = x.dtype == np.int16
    f = to_float32(x)
    try:
        import soxr

        y = soxr.resample(f, src_rate, dst_rate)
    except ImportError:
        n_out = int(round(len(f) * dst_rate / src_rate))
        pos = np.arange(n_out) * (src_rate / dst_rate)
        y = np.interp(pos, np.arange(len(f)), f).astype(np.float32)
    return to_int16(y) if was_int else y.astype(np.float32)


def split_frames(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    frame_ms: int = FRAME_MS,
    pad_last: bool = True,
) -> Iterator[np.ndarray]:
    """Yield consecutive ``frame_ms`` blocks; the last one is zero-padded."""
    n = sample_rate * frame_ms // 1000
    data = to_int16(samples)
    for i in range(0, len(data), n):
        block = data[i : i + n]
        if len(block) < n:
            if not pad_last:
                return
            block = np.concatenate([block, np.zeros(n - len(block), np.int16)])
        yield block


__all__ = [
    "FRAME_MS",
    "FRAME_SAMPLES",
    "SAMPLE_RATE",
    "AudioFrame",
    "level_from_rms",
    "resample",
    "rms",
    "split_frames",
    "to_float32",
    "to_int16",
]

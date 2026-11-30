"""Per-stage latency instrumentation (p50 / p95)."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from typing import Callable

# Stage names used by the engine.
WAKE_TO_LISTENING = "wake_to_listening"
STT_FIRST_PARTIAL = "stt_first_partial"
EOS_TO_FINAL = "eos_to_final"  # end of speech -> final transcript delivered
TTS_FIRST_AUDIO = "tts_first_audio"  # speak() call -> first audio frame played
EOS_TO_FIRST_AUDIO = "eos_to_first_audio"
BARGE_IN_STOP = "barge_in_stop"  # 250 ms speech threshold -> audio silent


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile (pct in 0..100)."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


class LatencyTracker:
    """Rolling per-stage samples with optional budget callbacks."""

    def __init__(self, *, window: int = 500) -> None:
        self._samples: dict[str, deque[float]] = defaultdict(
            lambda: deque(maxlen=window)
        )
        self._listeners: list[Callable[[str, float], None]] = []

    def on_record(self, fn: Callable[[str, float], None]) -> None:
        self._listeners.append(fn)

    def record(self, stage: str, ms: float) -> None:
        self._samples[stage].append(float(ms))
        for fn in self._listeners:
            fn(stage, float(ms))

    def samples(self, stage: str) -> list[float]:
        return list(self._samples.get(stage, ()))

    def summary(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for stage, vals in sorted(self._samples.items()):
            v = list(vals)
            out[stage] = {
                "n": len(v),
                "p50": round(percentile(v, 50), 2),
                "p95": round(percentile(v, 95), 2),
            }
        return out


__all__ = [
    "BARGE_IN_STOP",
    "EOS_TO_FINAL",
    "EOS_TO_FIRST_AUDIO",
    "STT_FIRST_PARTIAL",
    "TTS_FIRST_AUDIO",
    "WAKE_TO_LISTENING",
    "LatencyTracker",
    "percentile",
]

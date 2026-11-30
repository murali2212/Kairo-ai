"""Echo handling: keep Kairo from hearing itself while it talks.

Two implementations behind :class:`EchoCanceller`:

* :class:`WebRTCEchoCanceller`: the WebRTC Audio Processing Module (AEC3 +
  noise suppression + high-pass) from the ``livekit`` package's FFI. On a
  synthetic linear echo path it removes ~35-40 dB of echo (see tests). Real
  rooms with non-linear laptop speakers will do worse; calibrate per device.
* :class:`ReferenceGate`: the dependency-free fallback. It is **not** a
  canceller: it tracks how loud our own playback arrives at the mic and ducks
  mic frames that are not clearly louder than that echo estimate. Owner speech
  must be ~6 dB above the echo to barge in, and residual echo is attenuated
  rather than removed. Good enough to stop self-triggering, not for full duplex
  in loud playback.

Both consume the far-end (what we play) through :meth:`push_far` and keep it
aligned with capture by consuming 20 ms of far-end per 20 ms mic frame.
"""

from __future__ import annotations

import logging
from collections import deque
from typing import Any, Protocol, runtime_checkable

import numpy as np

from kairo.voice.audio.frames import SAMPLE_RATE, AudioFrame, resample, rms, to_int16

logger = logging.getLogger(__name__)


@runtime_checkable
class EchoCanceller(Protocol):
    name: str

    def push_far(self, samples: np.ndarray, sample_rate: int) -> None:
        """Audio handed to the speaker (any rate; resampled to 16 kHz)."""

    def process(self, frame: AudioFrame) -> AudioFrame:
        """Return the mic frame with our own playback removed or ducked."""

    def reset(self) -> None: ...

    def clear_far(self) -> None:
        """Forget queued far-end audio that will never play (after a flush)."""


class _FarQueue:
    """16 kHz far-end FIFO consumed in lock-step with capture."""

    def __init__(self, max_ms: float = 2000.0) -> None:
        self._buf = np.zeros(0, np.int16)
        self._max = int(SAMPLE_RATE * max_ms / 1000)

    def push(self, samples: np.ndarray, rate: int) -> None:
        data = to_int16(resample(np.asarray(samples), rate, SAMPLE_RATE))
        self._buf = np.concatenate([self._buf, data])[-self._max :]

    def pop(self, n: int) -> np.ndarray:
        out = self._buf[:n]
        self._buf = self._buf[n:]
        if len(out) < n:
            out = np.concatenate([out, np.zeros(n - len(out), np.int16)])
        return out

    def clear(self) -> None:
        self._buf = np.zeros(0, np.int16)


class NullEchoCanceller:
    name = "none"

    def push_far(self, samples: np.ndarray, sample_rate: int) -> None:
        return None

    def process(self, frame: AudioFrame) -> AudioFrame:
        return frame

    def reset(self) -> None:
        return None

    def clear_far(self) -> None:
        return None


class ReferenceGate:
    """Far-end reference gating/ducking (fallback, see module docstring).

    Args:
        margin_db: how much louder than the echo estimate the mic must be to
            pass through untouched.
        duck_gain: gain applied to frames judged to be echo only.
        window_ms: far-end history searched for the echo (covers device delay).
        initial_coupling: starting guess of mic level / speaker level.
    """

    name = "gate"

    def __init__(
        self,
        *,
        margin_db: float = 6.0,
        duck_gain: float = 0.05,
        window_ms: float = 240.0,
        initial_coupling: float = 0.6,
    ) -> None:
        self._margin = 10 ** (margin_db / 20.0)
        self._duck = duck_gain
        self._initial = initial_coupling
        self._coupling = initial_coupling
        self._far = _FarQueue()
        self._hist: deque[float] = deque(maxlen=max(1, int(window_ms // 20)))
        self._ratios: deque[float] = deque(maxlen=100)
        self.suppressed = False
        self.suppressed_frames = 0

    @property
    def coupling(self) -> float:
        return self._coupling

    def push_far(self, samples: np.ndarray, sample_rate: int) -> None:
        self._far.push(samples, sample_rate)

    def process(self, frame: AudioFrame) -> AudioFrame:
        far = self._far.pop(len(frame.samples))
        self._hist.append(rms(far))
        far_level = max(self._hist)
        near_level = frame.rms()
        if far_level < 1e-4:
            self.suppressed = False
            return frame
        ratio = near_level / far_level
        # Near-silent frames say nothing (echo not arrived yet); clear double
        # talk must not drag the echo estimate up.
        learning = len(self._ratios) < 10 or ratio <= self._coupling * self._margin
        if near_level > 1e-3 and learning:
            self._ratios.append(ratio)
        if len(self._ratios) >= 10:
            # Robust coupling estimate: most frames during playback are echo
            # only, so an upper quantile tracks the echo path; owner speech is
            # a minority and must beat it by ``margin_db``.
            self._coupling = float(np.quantile(np.fromiter(self._ratios, float), 0.75))
        echo_est = self._coupling * far_level
        if near_level < echo_est * self._margin:
            self.suppressed = True
            self.suppressed_frames += 1
            ducked = to_int16(frame.as_float() * self._duck)
            return AudioFrame(ducked, frame.sample_rate, frame.t_ms)
        self.suppressed = False
        return frame

    def clear_far(self) -> None:
        self._far.clear()

    def reset(self) -> None:
        self._far.clear()
        self._hist.clear()
        self._ratios.clear()
        self._coupling = self._initial
        self.suppressed = False


class WebRTCEchoCanceller:
    """WebRTC APM (AEC3) through ``livekit.rtc.AudioProcessingModule``."""

    name = "webrtc"

    def __init__(
        self,
        *,
        noise_suppression: bool = True,
        high_pass_filter: bool = True,
        auto_gain_control: bool = False,
        stream_delay_ms: int = 40,
    ) -> None:
        try:
            from livekit import rtc
        except ImportError as exc:
            raise RuntimeError(
                "WebRTC echo cancellation needs livekit: pip install livekit"
            ) from exc
        self._rtc: Any = rtc
        self._options = dict(
            echo_cancellation=True,
            noise_suppression=noise_suppression,
            high_pass_filter=high_pass_filter,
            auto_gain_control=auto_gain_control,
        )
        self._delay = stream_delay_ms
        self._far = _FarQueue()
        self._apm = self._new_apm()

    def _new_apm(self) -> Any:
        apm = self._rtc.AudioProcessingModule(**self._options)
        apm.set_stream_delay_ms(self._delay)
        return apm

    def push_far(self, samples: np.ndarray, sample_rate: int) -> None:
        self._far.push(samples, sample_rate)

    def process(self, frame: AudioFrame) -> AudioFrame:
        n10 = SAMPLE_RATE // 100
        near = to_int16(frame.samples)
        far = self._far.pop(len(near))
        out = np.empty_like(near)
        for i in range(0, len(near) - n10 + 1, n10):
            rev = self._rtc.AudioFrame(far[i : i + n10].tobytes(), SAMPLE_RATE, 1, n10)
            self._apm.process_reverse_stream(rev)
            cap = self._rtc.AudioFrame(near[i : i + n10].tobytes(), SAMPLE_RATE, 1, n10)
            self._apm.process_stream(cap)
            out[i : i + n10] = np.frombuffer(bytes(cap.data), dtype=np.int16)
        tail = len(near) % n10
        if tail:
            out[-tail:] = near[-tail:]
        return AudioFrame(out, frame.sample_rate, frame.t_ms)

    def clear_far(self) -> None:
        self._far.clear()

    def reset(self) -> None:
        self._far.clear()
        self._apm = self._new_apm()


def make_echo_canceller(kind: str = "auto") -> EchoCanceller:
    """``webrtc`` | ``gate`` | ``none`` | ``auto`` (WebRTC if installed, else gate)."""
    if kind == "none":
        return NullEchoCanceller()
    if kind == "gate":
        return ReferenceGate()
    if kind in ("webrtc", "auto"):
        try:
            return WebRTCEchoCanceller()
        except RuntimeError:
            if kind == "webrtc":
                raise
            logger.info("livekit not installed; using reference gating for echo")
            return ReferenceGate()
    raise ValueError(f"unknown echo canceller {kind!r}")


__all__ = [
    "EchoCanceller",
    "NullEchoCanceller",
    "ReferenceGate",
    "WebRTCEchoCanceller",
    "make_echo_canceller",
]

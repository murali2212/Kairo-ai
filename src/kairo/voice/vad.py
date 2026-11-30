"""Voice activity detection: Silero VAD (ONNX) with an energy fallback."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

import numpy as np

from kairo.voice.audio.frames import SAMPLE_RATE, AudioFrame


@runtime_checkable
class VAD(Protocol):
    name: str

    def process(self, frame: AudioFrame) -> float:
        """Speech probability (0..1) for this frame."""

    def reset(self) -> None: ...


class EnergyVAD:
    """Adaptive-noise-floor energy detector.

    Probability rises from 0 to 1 as the frame goes from ``snr_db`` to
    ``snr_db + 12`` dB above the tracked noise floor (and above ``min_dbfs``).
    """

    name = "energy"

    def __init__(
        self,
        *,
        snr_db: float = 6.0,
        min_dbfs: float = -45.0,
        initial_floor_dbfs: float = -60.0,
    ) -> None:
        self._snr = snr_db
        self._min = min_dbfs
        self._initial = initial_floor_dbfs
        self._floor = initial_floor_dbfs

    @property
    def noise_floor_dbfs(self) -> float:
        return self._floor

    def process(self, frame: AudioFrame) -> float:
        level = frame.rms()
        db = 20.0 * math.log10(level) if level > 1e-7 else -140.0
        p_snr = (db - self._floor - self._snr) / 12.0
        p_abs = (db - self._min) / 6.0
        p = float(min(1.0, max(0.0, min(p_snr, p_abs))))
        if p < 0.5:  # adapt only on non-speech: fast down, slow up
            rate = 0.3 if db < self._floor else 0.02
            self._floor += rate * (max(db, -100.0) - self._floor)
        return p

    def reset(self) -> None:
        self._floor = self._initial


class SileroVAD:
    """Silero VAD v5 ONNX (512-sample windows at 16 kHz with 64 samples of context).

    Args:
        model_path: ``silero_vad.onnx``.
        session_factory: test seam; defaults to ``onnxruntime.InferenceSession``.
    """

    name = "silero"
    WINDOW = 512
    CONTEXT = 64

    def __init__(
        self,
        model_path: str | Path,
        *,
        session_factory: Callable[[str], Any] | None = None,
    ) -> None:
        if session_factory is None:
            session_factory = _ort_session
        self._session = session_factory(str(model_path))
        self._pending = np.zeros(0, np.float32)
        self._last = 0.0
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), np.float32)
        self._context = np.zeros((1, self.CONTEXT), np.float32)
        self._pending = np.zeros(0, np.float32)
        self._last = 0.0

    def process(self, frame: AudioFrame) -> float:
        self._pending = np.concatenate([self._pending, frame.as_float()])
        while len(self._pending) >= self.WINDOW:
            chunk = self._pending[: self.WINDOW][None, :]
            self._pending = self._pending[self.WINDOW :]
            x = np.concatenate([self._context, chunk], axis=1)
            out, state = self._session.run(
                None,
                {
                    "input": x,
                    "state": self._state,
                    "sr": np.array(SAMPLE_RATE, np.int64),
                },
            )
            self._state = np.asarray(state, np.float32)
            self._context = x[:, -self.CONTEXT :]
            self._last = float(np.asarray(out).reshape(-1)[0])
        return self._last


def _ort_session(path: str) -> Any:
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise RuntimeError(
            "Silero VAD needs onnxruntime: pip install onnxruntime"
        ) from exc
    so = ort.SessionOptions()
    so.inter_op_num_threads = 1
    so.intra_op_num_threads = 1
    return ort.InferenceSession(
        path, sess_options=so, providers=["CPUExecutionProvider"]
    )


def make_vad(kind: str = "auto", *, silero_model: str = "") -> VAD:
    """``silero`` | ``energy`` | ``auto`` (Silero when the model file and
    onnxruntime are present, else energy)."""
    if kind == "energy":
        return EnergyVAD()
    if kind in ("silero", "auto"):
        path = silero_model or ""
        if path and Path(path).is_file():
            try:
                return SileroVAD(path)
            except RuntimeError:
                if kind == "silero":
                    raise
        elif kind == "silero":
            raise FileNotFoundError(f"Silero VAD model not found: {path!r}")
        return EnergyVAD()
    raise ValueError(f"unknown VAD {kind!r}")


__all__ = ["VAD", "EnergyVAD", "SileroVAD", "make_vad"]

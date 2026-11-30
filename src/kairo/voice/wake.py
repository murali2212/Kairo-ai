"""Wake word detection: openWakeWord adapter and a scripted fake."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, runtime_checkable

import numpy as np

from kairo.voice.audio.frames import AudioFrame

OWW_CHUNK = 1280  # 80 ms at 16 kHz, openWakeWord's native step


@runtime_checkable
class WakeWordDetector(Protocol):
    name: str

    def process(self, frame: AudioFrame) -> bool:
        """True on the frame where the wake phrase was detected."""

    def reset(self) -> None: ...


class OpenWakeWordDetector:
    """openWakeWord with a custom "hey kairo" model.

    Args:
        model_path: ONNX (or tflite) model trained for the phrase.
        threshold: score that counts as a detection.
        refractory_ms: ignore further detections for this long.
        melspec_model_path / embedding_model_path: optional feature models
            (openWakeWord downloads its defaults otherwise).
        model_factory: test seam returning an object with ``predict(np.int16)``
            -> ``{name: score}`` and ``reset()``.
    """

    name = "openwakeword"

    def __init__(
        self,
        model_path: str | Path,
        *,
        threshold: float = 0.5,
        refractory_ms: float = 1500.0,
        melspec_model_path: str = "",
        embedding_model_path: str = "",
        model_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.threshold = threshold
        self._refractory = refractory_ms
        path = str(model_path)
        if model_factory is None:
            if not Path(path).is_file():
                raise FileNotFoundError(f"wake word model not found: {path!r}")
            model_factory = _oww_model
        kwargs: dict[str, Any] = {}
        if melspec_model_path:
            kwargs["melspec_model_path"] = melspec_model_path
        if embedding_model_path:
            kwargs["embedding_model_path"] = embedding_model_path
        framework = "tflite" if path.endswith(".tflite") else "onnx"
        self._model = model_factory(
            wakeword_models=[path], inference_framework=framework, **kwargs
        )
        self._buf = np.zeros(0, np.int16)
        self._last_hit = float("-inf")
        self.last_score = 0.0

    def process(self, frame: AudioFrame) -> bool:
        self._buf = np.concatenate([self._buf, frame.samples])
        hit = False
        while len(self._buf) >= OWW_CHUNK:
            chunk, self._buf = self._buf[:OWW_CHUNK], self._buf[OWW_CHUNK:]
            scores = self._model.predict(chunk)
            self.last_score = max(scores.values(), default=0.0)
            if (
                self.last_score >= self.threshold
                and frame.t_ms - self._last_hit >= self._refractory
            ):
                self._last_hit = frame.t_ms
                hit = True
        return hit

    def reset(self) -> None:
        self._buf = np.zeros(0, np.int16)
        self._model.reset()


def _oww_model(**kwargs: Any) -> Any:
    try:
        from openwakeword.model import Model
    except ImportError as exc:
        raise RuntimeError(
            "wake word needs openwakeword: pip install openwakeword"
        ) from exc
    return Model(**kwargs)


class FakeWakeWord:
    """Fires at scripted times (ms) or when :meth:`trigger` is called."""

    name = "fake"

    def __init__(self, at_ms: Iterable[float] = ()) -> None:
        self._times = sorted(at_ms)
        self._manual = False
        self.fired: list[float] = []

    def trigger(self) -> None:
        self._manual = True

    def process(self, frame: AudioFrame) -> bool:
        if self._manual or (self._times and frame.t_ms >= self._times[0]):
            if not self._manual:
                self._times.pop(0)
            self._manual = False
            self.fired.append(frame.t_ms)
            return True
        return False

    def reset(self) -> None:
        self._manual = False


__all__ = ["FakeWakeWord", "OpenWakeWordDetector", "WakeWordDetector"]

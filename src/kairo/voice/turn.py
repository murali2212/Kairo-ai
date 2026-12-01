"""End-of-turn detection.

* :class:`SmartTurnModel`: Pipecat Smart Turn v3.x ONNX (8 s of audio ->
  P(turn complete)).
* :class:`HeuristicTurn`: required trailing silence adapts to how the
  transcript ends (filler/conjunction -> wait longer, ``.?!`` -> short).
* :class:`TurnDetector`: combines both and emits ``speculative`` (P > 0.6) and
  ``final`` signals once per pause.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from kairo.voice.config import TurnConfig
from kairo.voice.mel import fit_window, log_mel

FILLERS = frozenset(
    "um umm uh uhh er erm hmm like so and but or because cause then if when "
    "with to the a an of for that which who my your is are was can could would "
    "should will i you we they it in on at from about also plus".split()
)
_WORD = re.compile(r"[a-z']+")


class SmartTurnModel:
    """Smart Turn v3 ONNX: ``input_features`` (1, 80, 800) -> P(complete)."""

    name = "smart-turn-v3"

    def __init__(
        self,
        model_path: str | Path,
        *,
        session_factory: Callable[[str], Any] | None = None,
    ) -> None:
        if session_factory is None:
            if not Path(model_path).is_file():
                raise FileNotFoundError(f"Smart Turn model not found: {model_path!r}")
            from kairo.voice.vad import _ort_session

            session_factory = _ort_session
        self._session = session_factory(str(model_path))

    def predict(self, audio: np.ndarray) -> float:
        """``audio``: float32 16 kHz of the current turn (any length)."""
        feats = log_mel(fit_window(audio))[None, :, :]
        out = self._session.run(None, {"input_features": feats})
        return float(np.asarray(out[0]).reshape(-1)[0])


class HeuristicTurn:
    """Trailing silence needed before the turn counts as complete."""

    def __init__(self, cfg: TurnConfig | None = None) -> None:
        self.cfg = cfg or TurnConfig()

    def required_silence_ms(self, text: str) -> float:
        t = text.strip()
        if not t:
            return self.cfg.medium_silence_ms
        if t.endswith(("...", "…", ",", "-", "—")):
            return self.cfg.long_silence_ms
        if t[-1] in ".?!":
            return self.cfg.short_silence_ms
        words = _WORD.findall(t.lower())
        if words and words[-1] in FILLERS:
            return self.cfg.long_silence_ms
        return self.cfg.medium_silence_ms

    def probability(self, text: str, silence_ms: float) -> float:
        return min(1.0, silence_ms / self.required_silence_ms(text))


@dataclass(slots=True)
class TurnSignal:
    kind: str  # "speculative" | "final"
    probability: float
    silence_ms: float
    source: str  # "model" | "heuristic"


class TurnDetector:
    """Per-turn state machine. Feed every frame's VAD result plus the latest
    transcript; it returns at most one ``speculative`` and one ``final``
    signal per pause (a new speech burst re-arms speculation)."""

    def __init__(
        self,
        cfg: TurnConfig | None = None,
        *,
        model: SmartTurnModel | None = None,
        model_interval_ms: float = 200.0,
    ) -> None:
        self.cfg = cfg or TurnConfig()
        self.heuristic = HeuristicTurn(self.cfg)
        self.model = model
        self._model_interval = model_interval_ms
        self.reset()

    def reset(self) -> None:
        self.silence_ms = 0.0
        self.speech_ms = 0.0
        self._speculated = False
        self._final = False
        self._model_p: float | None = None
        self._model_at = -1.0
        self.model_calls = 0

    @property
    def is_final(self) -> bool:
        return self._final

    def update(
        self,
        is_speech: bool,
        frame_ms: float,
        text: str,
        audio: Callable[[], np.ndarray] | None = None,
    ) -> TurnSignal | None:
        if self._final:
            return None
        if is_speech:
            self.speech_ms += frame_ms
            self.silence_ms = 0.0
            self._speculated = False
            self._model_p = None
            self._model_at = -1.0
            return None
        self.silence_ms += frame_ms
        if self.speech_ms <= 0:
            return None  # nothing said yet
        p, source = self._probability(text, audio)
        final = self._is_final(text, p if source == "model" else None)
        if final:
            self._final = True
            return TurnSignal("final", max(p, 0.0), self.silence_ms, source)
        if p > self.cfg.speculative_threshold and not self._speculated:
            self._speculated = True
            return TurnSignal("speculative", p, self.silence_ms, source)
        return None

    def _probability(
        self, text: str, audio: Callable[[], np.ndarray] | None
    ) -> tuple[float, str]:
        if (
            self.model is not None
            and audio is not None
            and self.silence_ms >= self.cfg.min_silence_ms
        ):
            due = (
                self._model_at < 0
                or self.silence_ms - self._model_at >= self._model_interval
            )
            if due:
                self._model_p = self.model.predict(audio())
                self._model_at = self.silence_ms
                self.model_calls += 1
        if self._model_p is not None:
            return self._model_p, "model"
        return self.heuristic.probability(text, self.silence_ms), "heuristic"

    def _is_final(self, text: str, model_p: float | None) -> bool:
        s = self.silence_ms
        if model_p is None:
            return s >= self.heuristic.required_silence_ms(text)
        if model_p >= self.cfg.model_complete_threshold:
            return s >= self.cfg.min_silence_ms
        return s >= max(
            self.cfg.incomplete_timeout_ms, 2 * self.heuristic.required_silence_ms(text)
        )

    def force_final(self) -> TurnSignal:
        """Hold-to-talk release: the turn ends now."""
        self._final = True
        return TurnSignal("final", 1.0, self.silence_ms, "manual")


__all__ = ["FILLERS", "HeuristicTurn", "SmartTurnModel", "TurnDetector", "TurnSignal"]

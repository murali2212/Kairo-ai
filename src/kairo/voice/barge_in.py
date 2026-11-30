"""Barge-in policy: when the owner talks over Kairo, decide to stop or not.

* Hard interrupts ("stop", "wait", "cancel", "shut up", ...) stop at once.
* Otherwise speech must last ``min_speech_ms`` (250 ms). Then:
  content words -> stop; a backchannel ("mm-hmm", "yeah", "okay", "right")
  -> keep talking unless it runs past ``backchannel_max_ms`` (600 ms);
  no words yet -> wait at most ``transcript_grace_ms`` for the transcript,
  then stop (keeps the 150 ms stop budget).
* With an enrolled owner, speech that is not the owner's voice never
  interrupts (except hard interrupts).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kairo.voice.config import BargeInConfig

HARD_INTERRUPTS = ("stop", "wait", "cancel", "shut up", "hold on", "be quiet", "enough")
BACKCHANNELS = (
    "mm hmm", "mmhmm", "mhm", "mm", "hmm", "uh huh", "uh", "ah", "yeah", "yep",
    "yup", "okay", "ok", "right", "sure", "i see", "got it", "cool", "alright",
)  # fmt: skip
_HARD = re.compile(r"\b(?:" + "|".join(re.escape(h) for h in HARD_INTERRUPTS) + r")\b")
_BACK = re.compile(r"(?:" + "|".join(re.escape(b) for b in BACKCHANNELS) + r")")
END_SILENCE_MS = 200.0


def normalize(text: str) -> str:
    t = text.lower().replace("-", " ")
    t = re.sub(r"[^a-z' ]+", " ", t)
    return " ".join(t.split())


def classify(text: str) -> str:
    """``empty`` | ``hard`` | ``backchannel`` | ``content``."""
    n = normalize(text)
    if not n:
        return "empty"
    if _HARD.search(n):
        return "hard"
    if re.fullmatch(rf"{_BACK.pattern}(?: {_BACK.pattern})*", n):
        return "backchannel"
    return "content"


@dataclass(frozen=True, slots=True)
class BargeDecision:
    action: str  # "wait" | "interrupt" | "ignore"
    reason: str
    hard: bool = False


class BargeInTracker:
    """One episode of user speech while Kairo is talking."""

    def __init__(self, cfg: BargeInConfig, onset_ms: float) -> None:
        self.cfg = cfg
        self.onset_ms = onset_ms
        self.speech_ms = 0.0
        self.silence_ms = 0.0
        self.text = ""
        self.threshold_ms: float | None = None  # when speech reached min_speech_ms

    def on_frame(self, is_speech: bool, frame_ms: float, now_ms: float) -> None:
        if is_speech:
            self.speech_ms += frame_ms
            self.silence_ms = 0.0
            if self.threshold_ms is None and self.speech_ms >= self.cfg.min_speech_ms:
                self.threshold_ms = now_ms
        else:
            self.silence_ms += frame_ms

    def on_text(self, text: str) -> None:
        self.text = text

    @property
    def ended(self) -> bool:
        return self.speech_ms > 0 and self.silence_ms >= END_SILENCE_MS

    def decide(self, now_ms: float, owner_ok: bool | None = None) -> BargeDecision:
        kind = classify(self.text)
        if kind == "hard":
            return BargeDecision("interrupt", "hard interrupt", hard=True)
        if self.threshold_ms is None:
            if self.ended:
                return BargeDecision("ignore", "too short")
            return BargeDecision("wait", "under min speech")
        if owner_ok is False:
            return BargeDecision("ignore", "not the owner")
        if kind == "content":
            return BargeDecision("interrupt", "content")
        if kind == "backchannel":
            if self.speech_ms >= self.cfg.backchannel_max_ms:
                return BargeDecision("interrupt", "long backchannel")
            if self.ended:
                return BargeDecision("ignore", "backchannel")
            return BargeDecision("wait", "backchannel")
        if now_ms - self.threshold_ms >= self.cfg.transcript_grace_ms:
            return BargeDecision("interrupt", "speech without transcript")
        if self.ended:
            return BargeDecision("ignore", "short noise")
        return BargeDecision("wait", "awaiting transcript")


__all__ = [
    "BACKCHANNELS",
    "HARD_INTERRUPTS",
    "BargeDecision",
    "BargeInTracker",
    "classify",
    "normalize",
]

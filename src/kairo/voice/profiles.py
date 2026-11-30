"""Voice profiles and automatic fallback.

A profile pairs an STT and a TTS provider with latency budgets. When the
active profile's STT or TTS errors or exceeds its budget twice in a row, the
manager switches to the next available profile that does not use the failing
provider, and reports the change (callback + bus event).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping, Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VoiceProfile:
    name: str
    stt: str
    tts: str
    stt_budget_ms: float  # finish() -> final transcript
    tts_budget_ms: float  # first text sent -> first audio received
    needs_gpu: bool = False


DEFAULT_PROFILES: dict[str, VoiceProfile] = {
    "cloud-fast": VoiceProfile("cloud-fast", "deepgram", "elevenlabs", 500.0, 450.0),
    "hybrid": VoiceProfile("hybrid", "sherpa-streaming", "elevenlabs", 700.0, 450.0),
    "local-gpu": VoiceProfile(
        "local-gpu", "sherpa-streaming", "kokoro", 700.0, 600.0, True
    ),
    "local-cpu": VoiceProfile("local-cpu", "moonshine", "pocket", 900.0, 900.0),
}
FALLBACK_ORDER = ("cloud-fast", "hybrid", "local-gpu", "local-cpu")
FAILURES_TO_SWITCH = 2


def apply_overrides(
    profiles: Mapping[str, VoiceProfile], overrides: Mapping[str, Mapping[str, Any]]
) -> dict[str, VoiceProfile]:
    out = dict(profiles)
    for name, opts in overrides.items():
        base = out.get(name) or VoiceProfile(name, "", "", 800.0, 800.0)
        fields = {
            k: v for k, v in opts.items() if k in VoiceProfile.__dataclass_fields__
        }
        out[name] = replace(base, **fields)
    return out


ChangeFn = Callable[[str, str, str], None]  # (old, new, reason)
Availability = Callable[[VoiceProfile], "tuple[bool, str]"]


class ProfileManager:
    def __init__(
        self,
        profiles: Mapping[str, VoiceProfile],
        build_stt: Callable[[str], Any],
        build_tts: Callable[[str], Any],
        *,
        start: str = "auto",
        order: Sequence[str] = FALLBACK_ORDER,
        available: Availability | None = None,
        on_change: ChangeFn | None = None,
        failures_to_switch: int = FAILURES_TO_SWITCH,
    ) -> None:
        self.profiles = dict(profiles)
        self.order = [n for n in order if n in self.profiles] + [
            n for n in self.profiles if n not in order
        ]
        self._build_stt = build_stt
        self._build_tts = build_tts
        self._available = available or (lambda p: (True, ""))
        self._on_change = on_change
        self._limit = failures_to_switch
        self._stt: dict[str, Any] = {}
        self._tts: dict[str, Any] = {}
        self._failures = {"stt": 0, "tts": 0}
        self.history: list[tuple[str, str, str]] = []
        self.current = self.profiles[self.resolve(start)]

    def availability(self) -> dict[str, tuple[bool, str]]:
        return {n: self._available(self.profiles[n]) for n in self.order}

    def resolve(self, name: str) -> str:
        if name != "auto":
            if name not in self.profiles:
                raise ValueError(f"unknown voice profile {name!r}")
            return name
        reasons = []
        for n in self.order:
            ok, why = self._available(self.profiles[n])
            if ok:
                return n
            reasons.append(f"{n}: {why}")
        raise RuntimeError("no voice profile is available (" + "; ".join(reasons) + ")")

    def stt(self) -> Any:
        name = self.current.stt
        if name not in self._stt:
            self._stt[name] = self._build_stt(name)
        return self._stt[name]

    def tts(self) -> Any:
        name = self.current.tts
        if name not in self._tts:
            self._tts[name] = self._build_tts(name)
        return self._tts[name]

    # -- health reporting --------------------------------------------------
    def report_latency(self, component: str, ms: float) -> bool:
        budget = (
            self.current.stt_budget_ms
            if component == "stt"
            else self.current.tts_budget_ms
        )
        if ms > budget:
            return self._fail(
                component, f"{component} took {ms:.0f} ms (budget {budget:.0f})"
            )
        self._failures[component] = 0
        return False

    def report_error(self, component: str, exc: BaseException) -> bool:
        return self._fail(component, f"{component} error: {type(exc).__name__}: {exc}")

    def _fail(self, component: str, reason: str) -> bool:
        self._failures[component] += 1
        logger.warning("voice profile %s: %s", self.current.name, reason)
        if self._failures[component] < self._limit:
            return False
        return self.fall_back(component, reason)

    def fall_back(self, component: str, reason: str) -> bool:
        """Switch to the next usable profile; True if switched."""
        bad = getattr(self.current, component)
        names = self.order
        idx = names.index(self.current.name)
        for n in names[idx + 1 :]:
            p = self.profiles[n]
            if getattr(p, component) == bad:
                continue
            ok, _ = self._available(p)
            if ok:
                return self.switch(n, reason)
        logger.error("voice: no fallback profile after %s", reason)
        self._failures[component] = 0
        return False

    def switch(self, name: str, reason: str = "manual") -> bool:
        if name == self.current.name:
            return False
        old = self.current.name
        self.current = self.profiles[name]
        self._failures = {"stt": 0, "tts": 0}
        self.history.append((old, name, reason))
        if self._on_change is not None:
            self._on_change(old, name, reason)
        return True


__all__ = [
    "DEFAULT_PROFILES",
    "FAILURES_TO_SWITCH",
    "FALLBACK_ORDER",
    "ProfileManager",
    "VoiceProfile",
    "apply_overrides",
]

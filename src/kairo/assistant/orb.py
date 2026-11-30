"""Orb state machine: derives the orb's state from what Kairo is doing.

The state is computed from flags, highest priority first:
``error`` (briefly, after a failure) > ``needs_you`` (confirmation pending) >
``speaking`` > ``thinking`` (a turn is in progress) > ``working`` (background
tasks) > ``listening`` > ``idle``. Every change publishes ``ui.orb_state``;
audio levels from the voice engine are relayed at most ~30 Hz.
"""

from __future__ import annotations

import time
from typing import Any, Mapping

from kairo.assistant.bus import EventBus
from kairo.assistant.contracts import OrbState, Topic

LEVEL_INTERVAL_S = 1.0 / 30.0
ERROR_HOLD_S = 1.5


class OrbTracker:
    """Tracks flags and publishes orb transitions."""

    def __init__(self, bus: EventBus, *, error_hold_s: float = ERROR_HOLD_S) -> None:
        self._bus = bus
        self.listening = False
        self.speaking = False
        self.thinking = 0  # number of turns in progress
        self.confirming = False
        self.working = False
        self._error_until = 0.0
        self._error_hold_s = error_hold_s
        self._level = 0.0
        self._last_level_at = 0.0
        self.state = OrbState.IDLE
        self.history: list[OrbState] = []

    def compute(self) -> OrbState:
        if time.monotonic() < self._error_until:
            return OrbState.ERROR
        if self.confirming:
            return OrbState.NEEDS_YOU
        if self.speaking:
            return OrbState.SPEAKING
        if self.thinking > 0:
            return OrbState.THINKING
        if self.working:
            return OrbState.WORKING
        if self.listening:
            return OrbState.LISTENING
        return OrbState.IDLE

    def refresh(self) -> OrbState:
        new = self.compute()
        if new != self.state:
            self.state = new
            self.history.append(new)
            self._bus.publish(
                Topic.ORB_STATE, {"state": new.value, "level": self._level}
            )
        return new

    # -- flag setters --------------------------------------------------------
    def set_listening(self, on: bool) -> None:
        self.listening = on
        self.refresh()

    def set_speaking(self, on: bool) -> None:
        self.speaking = on
        self.refresh()

    def turn_started(self) -> None:
        self.thinking += 1
        self.listening = False
        self.refresh()

    def turn_finished(self) -> None:
        self.thinking = max(0, self.thinking - 1)
        self.refresh()

    def set_confirming(self, on: bool) -> None:
        self.confirming = on
        self.refresh()

    def set_working(self, on: bool) -> None:
        self.working = on
        self.refresh()

    def error(self) -> None:
        self._error_until = time.monotonic() + self._error_hold_s
        self.refresh()

    def clear_error(self) -> None:
        self._error_until = 0.0
        self.refresh()

    def reset(self) -> None:
        """Back to idle (panic)."""
        self.speaking = self.confirming = self.listening = False
        self.thinking = 0
        self._error_until = 0.0
        self.refresh()

    def level(self, value: float) -> bool:
        """Relay a mic/speech loudness level (throttled). Returns True if sent."""
        self._level = max(0.0, min(1.0, float(value)))
        now = time.monotonic()
        if now - self._last_level_at < LEVEL_INTERVAL_S:
            return False
        self._last_level_at = now
        self._bus.publish(
            Topic.ORB_STATE, {"state": self.state.value, "level": self._level}
        )
        return True

    # -- bus wiring ------------------------------------------------------------
    def on_voice_event(self, topic: str, payload: Mapping[str, Any]) -> None:
        """Bus handler for voice topics."""
        if topic in (Topic.WAKE.value, Topic.PARTIAL.value):
            self.set_listening(True)
        elif topic == Topic.LISTENING.value:
            self.set_listening(bool(payload.get("on", payload.get("listening", True))))
        elif topic == Topic.SPEAKING_START.value:
            self.set_speaking(True)
        elif topic == Topic.SPEAKING_END.value:
            self.set_speaking(False)
        elif topic == "voice.level":
            self.level(float(payload.get("level", 0.0)))

    def snapshot(self) -> dict[str, Any]:
        return {"state": self.state.value, "level": self._level}


VOICE_TOPICS = (
    Topic.WAKE,
    Topic.LISTENING,
    Topic.PARTIAL,
    Topic.SPEAKING_START,
    Topic.SPEAKING_END,
    "voice.level",
)

__all__ = ["LEVEL_INTERVAL_S", "OrbTracker", "VOICE_TOPICS"]

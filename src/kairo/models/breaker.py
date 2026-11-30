"""Per-provider circuit breaker (closed -> open -> half-open -> closed).

* closed: calls flow; ``failure_threshold`` consecutive failures open it.
* open: calls are skipped until ``cooldown`` elapses (doubling after every
  failed probe, capped at ``max_cooldown``). A 429 with ``Retry-After`` opens it
  for exactly that long.
* half-open: one probe call is allowed; success closes, failure re-opens.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from kairo.models.clock import Clock

State = Literal["closed", "open", "half_open"]


@dataclass(slots=True)
class BreakerSnapshot:
    state: State
    failures: int
    opened_until: float
    cooldown: float


class CircuitBreaker:
    def __init__(
        self,
        clock: Clock,
        *,
        failure_threshold: int = 3,
        cooldown: float = 30.0,
        max_cooldown: float = 300.0,
    ) -> None:
        self._clock = clock
        self._threshold = max(1, failure_threshold)
        self._base_cooldown = cooldown
        self._cooldown = cooldown
        self._max_cooldown = max_cooldown
        self._failures = 0
        self._state: State = "closed"
        self._opened_until = 0.0
        self._probe_in_flight = False

    @property
    def state(self) -> State:
        if self._state == "open" and self._clock.now() >= self._opened_until:
            return "half_open"
        return self._state

    def allow(self) -> bool:
        """May a call go to this provider now? Claims the half-open probe slot."""
        state = self.state
        if state == "closed":
            return True
        if state == "half_open" and not self._probe_in_flight:
            self._state = "half_open"
            self._probe_in_flight = True
            return True
        return False

    def record_success(self) -> None:
        self._failures = 0
        self._state = "closed"
        self._cooldown = self._base_cooldown
        self._probe_in_flight = False

    def record_failure(self, *, retry_after: float | None = None) -> None:
        was_probe = self._probe_in_flight
        self._probe_in_flight = False
        self._failures += 1
        if retry_after is not None and retry_after > 0:
            self._open(retry_after)
            return
        if was_probe:
            self._cooldown = min(self._cooldown * 2, self._max_cooldown)
            self._open(self._cooldown)
        elif self._failures >= self._threshold:
            self._open(self._cooldown)

    def release(self) -> None:
        """An allowed call ended without a verdict (cancelled, bad request)."""
        self._probe_in_flight = False

    def _open(self, seconds: float) -> None:
        self._state = "open"
        self._opened_until = self._clock.now() + seconds

    def snapshot(self) -> BreakerSnapshot:
        return BreakerSnapshot(
            self.state, self._failures, self._opened_until, self._cooldown
        )


__all__ = ["BreakerSnapshot", "CircuitBreaker"]

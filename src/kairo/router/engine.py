"""The Router: where a request goes (route) and which model role handles it.

Decision order:

1. A user correction for this exact phrase (``learn_correction``) wins.
2. INSTANT when the Reflex engine would handle it (if one is wired in).
3. Stage-1 rules (:mod:`kairo.router.rules`).
4. Stage-2 naive Bayes classifier trained on the shipped seed set plus the
   user's corrections; an unsure EASY guess is bumped to WORK ("unsure: the
   stronger model").

Model roles: EASY -> ``fast``, SHOW -> ``vision``, WORK/AGENT -> ``smart``, with
``code`` for coding work and ``vision`` when the request points at the screen.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Mapping

from kairo.assistant.contracts import Route, RouteDecision
from kairo.assistant.interfaces import RouteContext
from kairo.reflex.text import normalize
from kairo.router.classifier import NaiveBayes
from kairo.router.rules import CODE_RE, SCREEN_RE, apply_rules
from kairo.router.seed import SEED

log = logging.getLogger(__name__)

ACK_THRESHOLD_MS = 1500.0
DEFAULT_LATENCY_MS: dict[Route, float] = {
    Route.INSTANT: 150.0,
    Route.EASY: 800.0,
    Route.SHOW: 2500.0,
    Route.WORK: 4000.0,
    Route.AGENT: 30000.0,
}
UNSURE = 0.55
CORRECTION_WEIGHT = 3


def needs_ack(decision: RouteDecision) -> bool:
    """Should Kairo say "on it" before the answer arrives?"""
    return decision.expected_ms > ACK_THRESHOLD_MS


class Router:
    """Implements :class:`kairo.assistant.interfaces.RouterEngine`."""

    def __init__(
        self,
        *,
        reflex: Any | None = None,
        store_path: str | os.PathLike[str] | None = None,
        latency_ms: Mapping[Route, float] | None = None,
    ) -> None:
        self.reflex = reflex
        self.latency = {**DEFAULT_LATENCY_MS, **dict(latency_ms or {})}
        self.path = _store_file(store_path)
        self._lock = threading.RLock()
        self.corrections: dict[str, Route] = {}
        self.model = NaiveBayes().fit(SEED)
        for text, route in self._load():
            self._apply_correction(text, route)

    # ------------------------------------------------------------ public API

    def route(self, text: str, ctx: RouteContext | None = None) -> RouteDecision:
        ctx = ctx or RouteContext()
        decision = self._decide(text, ctx)
        if ctx.recent_failures > 0:
            stronger = self.escalate(decision, "recent failures")
            if stronger is not None:
                return stronger
        return decision

    def escalate(self, decision: RouteDecision, reason: str) -> RouteDecision | None:
        """Next stronger route/model: easy -> work -> agent, fast -> smart."""
        route, role = decision.route, decision.model_role
        nxt: tuple[Route, str] | None
        if route is Route.INSTANT:
            nxt = (Route.EASY, "fast")
        elif route is Route.EASY:
            nxt = (Route.WORK, "vision" if role == "vision" else "smart")
        elif route is Route.WORK:
            nxt = (Route.AGENT, "code" if role == "code" else "smart")
        elif route is Route.SHOW:
            nxt = (Route.SHOW, "smart") if role != "smart" else None
        else:  # AGENT
            nxt = (Route.AGENT, "smart") if role in ("fast", "vision") else None
        if nxt is None:
            return None
        return self._decision(
            nxt[0], nxt[1], f"escalated ({reason}) from {route.value}"
        )

    def learn_correction(self, text: str, route: Route | str) -> None:
        """The user said the route was wrong: remember it and retrain."""
        route = Route(route)
        key = normalize(text)
        if not key:
            raise ValueError("cannot learn a correction for empty text")
        with self._lock:
            self._apply_correction(key, route)
            self._save()

    # ------------------------------------------------------------ internals

    def _decide(self, text: str, ctx: RouteContext) -> RouteDecision:
        t = normalize(text)
        if not t:
            return self._decision(Route.EASY, "fast", "empty")
        with self._lock:
            corrected = self.corrections.get(t)
        if corrected is not None:
            return self._decision(
                corrected, self._role(corrected, t, ctx), "correction"
            )
        if self.reflex is not None:
            preview = getattr(self.reflex, "preview", None)
            if preview is not None and preview(text).handled:
                return self._decision(Route.INSTANT, "fast", "reflex")
        hit = apply_rules(t)
        if hit is not None:
            route, reason = hit.route, hit.reason
        else:
            with self._lock:
                label, p = self.model.predict(t)
            route = Route(label)
            reason = f"classifier:{label}:{p:.2f}"
            if route is Route.EASY and p < UNSURE:
                route, reason = Route.WORK, reason + ":unsure"
        if ctx.has_screen_reference and route is Route.EASY:
            route, reason = Route.WORK, reason + ":screen"
        return self._decision(route, self._role(route, t, ctx), reason)

    def _role(self, route: Route, text: str, ctx: RouteContext) -> str:
        if route in (Route.INSTANT, Route.EASY):
            return "fast"
        if route is Route.SHOW:
            return "vision"
        if CODE_RE.search(text):
            return "code"
        if ctx.has_screen_reference or SCREEN_RE.search(text):
            return "vision" if route is Route.WORK else "smart"
        return "smart"

    def _decision(self, route: Route, role: str, reason: str) -> RouteDecision:
        return RouteDecision(
            route=route,
            model_role=role,
            reason=reason,
            expected_ms=float(self.latency[route]),
        )

    def _apply_correction(self, text: str, route: Route) -> None:
        self.corrections[text] = route
        self.model.add(text, route.value, weight=CORRECTION_WEIGHT)

    # ---- persistence

    def _load(self) -> list[tuple[str, Route]]:
        if self.path is None or not self.path.exists():
            return []
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            return [(str(c["text"]), Route(c["route"])) for c in doc["corrections"]]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning(
                "router corrections %s unreadable (%s)", self.path, type(exc).__name__
            )
            return []

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "version": 1,
            "corrections": [
                {"text": t, "route": r.value} for t, r in self.corrections.items()
            ],
        }
        fd, tmp = tempfile.mkstemp(
            prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def _store_file(path: str | os.PathLike[str] | None) -> Path | None:
    if path is None:
        return None
    p = Path(path)
    if p.is_dir() or (not p.suffix and not p.exists()):
        p = p / "router.json"
    return p


__all__ = ["ACK_THRESHOLD_MS", "DEFAULT_LATENCY_MS", "Router", "needs_ack"]

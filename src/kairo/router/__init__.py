"""Kairo Router: picks the route (instant/easy/show/work/agent) and model role.

See ``docs/KAIRO_SPEC.md`` section 6.3. Stage 1 extends the routing rules of
atticus-mac's ``ask_route`` (https://github.com/SaarthurR/atticus-mac, MIT
License); stage 2 is a small pure-Python naive Bayes classifier trained on the
seed set in :mod:`kairo.router.seed` plus the owner's corrections.
"""

from __future__ import annotations

import os
from typing import Mapping

from kairo.assistant.contracts import Route
from kairo.assistant.interfaces import ReflexEngine
from kairo.router.engine import ACK_THRESHOLD_MS, DEFAULT_LATENCY_MS, Router, needs_ack


def build_router(
    *,
    reflex: ReflexEngine | None = None,
    store_path: str | os.PathLike[str] | None = None,
    latency_ms: Mapping[Route, float] | None = None,
    fake: bool = False,
) -> Router:
    """Build the router.

    ``reflex`` (optional) lets the router answer INSTANT for requests the Reflex
    engine handles (it calls ``reflex.preview``). ``store_path`` is a JSON file
    (or directory, which gets ``router.json``) for persisted corrections;
    ``None`` keeps corrections in memory. ``latency_ms`` overrides the per-route
    estimates. The router is deterministic, so ``fake`` changes nothing.
    """
    return Router(reflex=reflex, store_path=store_path, latency_ms=latency_ms)


__all__ = [
    "ACK_THRESHOLD_MS",
    "DEFAULT_LATENCY_MS",
    "Router",
    "build_router",
    "needs_ack",
]

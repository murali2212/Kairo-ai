"""Kairo Reflex: the instant, zero-AI fast path and learned replay.

See ``docs/KAIRO_SPEC.md`` section 6.2. Public entry points:

* :func:`build_reflex` -> a :class:`~kairo.assistant.interfaces.ReflexEngine`
* :func:`build_providers` -> ``[ToolProvider]`` for ``answer.math`` / ``answer.convert``
* :class:`StaticAppIndex` -> a simple :class:`~kairo.assistant.interfaces.AppIndex`

Credits: the learn-once-then-replay design, the order-insensitive phrase key,
slot swap, named shortcuts, deixis guard and spoken arithmetic are ideas ported
from atticus-mac (https://github.com/SaarthurR/atticus-mac, MIT License,
``atticus.py``: ``fast``, ``learn``, ``replay``, ``learning_key``,
``shortcut_grounded``, ``arithmetic``). The code here is a new implementation.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Callable

from kairo.assistant.interfaces import AppIndex
from kairo.reflex.apps import StaticAppIndex
from kairo.reflex.engine import Reflex
from kairo.reflex.providers import AnswerProvider
from kairo.reflex.store import ReplayStore

FAKE_NOW = datetime(2026, 1, 5, 9, 0, 0)


def build_reflex(
    *,
    app_index: AppIndex | None = None,
    store_path: str | os.PathLike[str] | None = None,
    fake: bool = False,
    clock: Callable[[], datetime] | None = None,
) -> Reflex:
    """Build the Reflex engine.

    ``app_index`` defaults to :class:`StaticAppIndex`. ``store_path`` is a JSON
    file (or a directory, which gets ``reflex.json``) for learned replays and
    shortcuts; ``None`` keeps them in memory. ``fake=True`` gives a
    deterministic instance: in-memory store unless a path is given and a fixed
    clock (:data:`FAKE_NOW`) unless ``clock`` is given.
    """
    if clock is None:
        clock = (lambda: FAKE_NOW) if fake else datetime.now
    return Reflex(
        app_index=app_index if app_index is not None else StaticAppIndex(),
        store=ReplayStore(store_path),
        clock=clock,
    )


def build_providers(*, fake: bool = False) -> list[AnswerProvider]:
    """Tool providers for ``answer.math`` / ``answer.convert``.

    Returns a list, as ``kairo.assistant.tools.ToolRegistry.register_all``
    expects. The provider is pure, so ``fake`` changes nothing.
    """
    return [AnswerProvider()]


__all__ = [
    "FAKE_NOW",
    "AnswerProvider",
    "Reflex",
    "ReplayStore",
    "StaticAppIndex",
    "build_providers",
    "build_reflex",
]

"""Kairo assistant core: bus, executor, brain loop, IPC and daemon.

Importing this package stays cheap (the contracts are on the hot path); the
daemon is imported lazily by :func:`health` and :func:`build_kairo`.
"""

from __future__ import annotations

from typing import Any


def health() -> dict[str, Any]:
    """Health of the Kairo core running in this process."""
    from kairo.assistant.daemon import current

    kairo = current()
    if kairo is None:
        return {"ok": False, "running": False}
    return kairo.health()


def build_kairo(**kwargs: Any) -> Any:
    """Lazy alias for :func:`kairo.assistant.daemon.build_kairo`."""
    from kairo.assistant.daemon import build_kairo as _build

    return _build(**kwargs)


__all__ = ["build_kairo", "health"]

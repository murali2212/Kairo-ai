"""Kairo Hands: Windows computer control as Kairo tools.

Public entry points::

    build_providers(*, platform="auto", sim=None, ...) -> list[ToolProvider]
    build_app_index(*, platform="auto", sim=None, ...) -> AppIndex

``platform`` is ``"windows"`` (the real driver in :mod:`kairo.hands.windows`),
``"fake"`` (the simulator in :mod:`kairo.hands.fake`) or ``"auto"`` (Windows
on ``win32``, otherwise the simulator, with a warning). Heavy and
Windows-only modules are imported lazily inside these functions.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from kairo.assistant.contracts import ToolProvider
    from kairo.hands.appindex import CachedAppIndex
    from kairo.hands.fake.sim import FakeDesktop
    from kairo.hands.providers.base import SearchFn

logger = logging.getLogger(__name__)

HANDS_GROUPS = (
    "apps",
    "windows",
    "web",
    "files",
    "media",
    "system",
    "clipboard",
    "input",
    "uia",
    "shell",
    "notify",
    "timer",
)


def _platform(platform: str, fake: bool) -> str:
    if fake:
        return "fake"
    if platform == "auto":
        if sys.platform == "win32":
            return "windows"
        logger.warning("Kairo Hands: not on Windows, using the simulated desktop")
        return "fake"
    if platform not in ("windows", "fake"):
        raise ValueError(f"unknown platform {platform!r}; use auto, windows or fake")
    if platform == "windows" and sys.platform != "win32":
        raise RuntimeError("the Windows Hands driver needs Windows")
    return platform


def _state_dir() -> str:
    from kairo.core.paths import get_data_dir

    return str(get_data_dir() / "hands")


def build_app_index(
    *,
    platform: str = "auto",
    sim: Optional[FakeDesktop] = None,
    fake: bool = False,
    cache_path: Optional[str] = None,
    refresh_s: float = 6 * 3600.0,
) -> CachedAppIndex:
    """An ``AppIndex`` of installed apps.

    On Windows: Start-menu apps (``Get-StartApps`` AUMIDs plus ``.lnk``
    targets), cached on disk and refreshed in the background every
    ``refresh_s`` seconds. On the simulator: ``sim``'s installed apps, always
    current.
    """
    from kairo.hands.appindex import CachedAppIndex

    if _platform(platform, fake) == "fake":
        from kairo.hands.fake.backend import fake_backend
        from kairo.hands.fake.sim import FakeDesktop

        backend = fake_backend(sim or FakeDesktop())
        return CachedAppIndex(
            backend.apps.installed_apps, refresh_s=0.0, background=False
        )
    from kairo.hands.windows.apps import enumerate_start_apps

    path = cache_path or os.path.join(_state_dir(), "apps.json")
    return CachedAppIndex(enumerate_start_apps, refresh_s=refresh_s, cache_path=path)


def build_providers(
    *,
    platform: str = "auto",
    sim: Optional[FakeDesktop] = None,
    fake: bool = False,
    search: Optional[SearchFn] = None,
    app_index: Optional[CachedAppIndex] = None,
    state_dir: Optional[str] = None,
) -> list[ToolProvider]:
    """One ``ToolProvider`` per Hands tool group (see :data:`HANDS_GROUPS`).

    ``search`` replaces the ``web.search`` backend (default: the platform
    ``web_search`` tool on Windows, ``sim.search`` on the simulator).
    ``state_dir`` is where undo backups are kept. ``app_index`` is reused
    when it is a :class:`~kairo.hands.appindex.CachedAppIndex` (it needs
    ``lookup`` for ambiguity reporting); on the simulator only together with
    an explicit ``sim``.
    """
    from kairo.hands.providers import all_providers
    from kairo.hands.providers.base import HandsContext
    from kairo.hands.providers.shell import TimerService

    kind = _platform(platform, fake)
    extras: dict[str, Any] = {}
    if kind == "fake":
        from kairo.hands.fake.backend import fake_backend
        from kairo.hands.fake.sim import FakeDesktop

        desktop = sim or FakeDesktop()
        backend = fake_backend(desktop)
        # The simulator's own index always matches its installed apps; an
        # injected index is only used when it is bound to this ``sim``.
        index = (
            app_index
            if sim is not None and hasattr(app_index, "lookup")
            else build_app_index(platform="fake", sim=desktop)
        )
        ctx = HandsContext(
            backend=backend,
            apps=index,
            search=search or desktop.search,
            state_dir=state_dir or desktop.fs.home() + "\\AppData\\Local\\Kairo\\hands",
            clock=lambda: desktop.time,
            now=desktop.now,
        )
        timers = TimerService(
            backend.notifier, backend.call, sleep=desktop.sleep, clock=ctx.clock
        )
        extras["desktop"] = desktop
    else:
        from kairo.hands.providers.web import platform_web_search
        from kairo.hands.windows.backend import windows_backend

        backend = windows_backend()
        ctx = HandsContext(
            backend=backend,
            apps=app_index
            if hasattr(app_index, "lookup")
            else build_app_index(platform="windows"),
            search=search or platform_web_search,
            state_dir=state_dir or _state_dir(),
        )
        timers = TimerService(backend.notifier, backend.call)
    ctx.extras.update(extras, timers=timers)
    return all_providers(ctx, timers)


__all__ = ["HANDS_GROUPS", "build_app_index", "build_providers"]

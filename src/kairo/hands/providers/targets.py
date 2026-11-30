"""Resolve spoken app names to installed apps and to open windows."""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, Optional, TypeVar

from kairo.hands.api import AppEntry, ErrorCode, HandsError, WindowInfo
from kairo.hands.appindex import MIN_SCORE, normalize, score
from kairo.hands.providers.base import HandsContext, human_list

T = TypeVar("T")

ACTIVE_WORDS = frozenset(
    {"", "active", "this", "current", "focused", "foreground", "it", "this window"}
)


def resolve_app(ctx: HandsContext, spoken: str) -> AppEntry:
    """The installed app for ``spoken``; raises APP_NOT_INSTALLED or AMBIGUOUS."""
    result = ctx.apps.lookup(spoken)
    if result.match is not None:
        return result.match
    if result.ambiguous:
        names = [m.entry.name for m in result.candidates[:4]]
        raise HandsError(
            ErrorCode.AMBIGUOUS,
            f"Which one: {human_list(names)}?",
            data={"candidates": names},
        )
    raise HandsError(
        ErrorCode.APP_NOT_INSTALLED, f"I couldn't find {spoken} on this PC."
    )


def _window_keys(win: WindowInfo) -> set[str]:
    keys = {normalize(win.app), normalize(win.exe_stem)}
    if " - " in win.title:
        keys.add(normalize(win.title.rsplit(" - ", 1)[-1]))
    keys.discard("")
    return keys


def windows_of(windows: list[WindowInfo], entry: AppEntry) -> list[WindowInfo]:
    """Windows that belong to ``entry`` (by app name, exe name or title suffix)."""
    want = {normalize(entry.name)}
    if entry.exe:
        want.add(normalize(entry.exe_stem))
    want.discard("")
    return [w for w in windows if _window_keys(w) & want]


async def find_windows(ctx: HandsContext, spoken: str) -> tuple[list[WindowInfo], str]:
    """Open windows for ``spoken`` front to back, plus a display name.

    ``"active"``/``"this"`` means the foreground window. Raises NO_WINDOW,
    AMBIGUOUS or APP_NOT_INSTALLED with a user-facing message.
    """
    wm = ctx.backend.windows
    windows: list[WindowInfo] = await ctx.call(wm.list_windows)
    key = " ".join(spoken.lower().split())
    if key in ACTIVE_WORDS:
        fg = await ctx.call(wm.foreground)
        active = [w for w in windows if w.handle == fg] or [
            w for w in windows if w.focused
        ]
        if not active:
            raise HandsError(ErrorCode.NO_WINDOW, "No window is active right now.")
        return active, active[0].app or "the window"
    result = ctx.apps.lookup(spoken)
    if result.match is not None:
        found = windows_of(windows, result.match)
        if found:
            return found, result.match.name
    # Not (uniquely) in the Start menu, or a portable app: match open windows.
    scored = []
    for w in windows:
        s = max(
            score(spoken, AppEntry(w.app, exe=w.exe)),
            1.0 if normalize(spoken) in _window_keys(w) else 0.0,
        )
        if s >= MIN_SCORE:
            scored.append((s, w))
    if scored:
        best = max(s for s, _ in scored)
        apps = {normalize(w.app) for s, w in scored if best - s <= 0.03}
        if len(apps) == 1:
            found = [w for s, w in scored if best - s <= 0.03]
            return found, found[0].app
    if result.ambiguous:
        names = [m.entry.name for m in result.candidates[:4]]
        raise HandsError(
            ErrorCode.AMBIGUOUS,
            f"Which one: {human_list(names)}?",
            data={"candidates": names},
        )
    if result.match is not None:
        raise HandsError(ErrorCode.NO_WINDOW, f"{result.match.name} isn't open.")
    raise HandsError(ErrorCode.NO_WINDOW, f"I can't find a window for {spoken}.")


async def wait_for(
    ctx: HandsContext,
    probe: Callable[[], Awaitable[Optional[T]]],
    *,
    timeout: Optional[float] = None,
) -> Optional[T]:
    """Poll ``probe`` until it returns a truthy value or the settle time ends."""
    backend = ctx.backend
    limit = backend.settle_s if timeout is None else timeout
    end = time.monotonic() + limit
    while True:
        value = await probe()
        if value:
            return value
        if time.monotonic() >= end:
            return value
        await asyncio.sleep(backend.poll_interval_s)


__all__ = ["ACTIVE_WORDS", "find_windows", "resolve_app", "wait_for", "windows_of"]

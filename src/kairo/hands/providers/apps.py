"""``apps.*``: launch or focus, close gracefully, list running apps."""

from __future__ import annotations

from typing import Any

from kairo.assistant.contracts import ActionResult
from kairo.hands.api import WindowInfo
from kairo.hands.providers.base import (
    Provider,
    arg_str,
    human_list,
    ok,
    tool,
    undoer,
)
from kairo.hands.providers.targets import (
    find_windows,
    resolve_app,
    wait_for,
    windows_of,
)


class AppsProvider(Provider):
    group = "apps"

    async def _windows(self) -> list[WindowInfo]:
        return await self.ctx.call(self.ctx.backend.windows.list_windows)

    @tool("apps.open")
    async def open(self, args: dict[str, Any]) -> ActionResult:
        entry = resolve_app(self.ctx, arg_str(args, "name"))
        wm = self.ctx.backend.windows
        prev = await self.ctx.call(wm.foreground)
        existing = windows_of(await self._windows(), entry)
        if existing:
            target = existing[0]
            await self.ctx.call(wm.focus, target.handle)
            fg = await self.ctx.call(wm.foreground)
            undo = self.token(
                "apps.open",
                {"launched": False, "app": entry.name, "prev_focus": prev},
                f"switch back from {entry.name}",
            )
            return ok(
                f"Switched to {entry.name}.",
                output={"app": entry.name, "handle": target.handle, "launched": False},
                undo=undo,
                verified=fg == target.handle,
            )
        before = {w.handle for w in await self._windows()}
        await self.ctx.call(self.ctx.backend.apps.launch, entry)

        async def new_windows() -> list[WindowInfo]:
            return [
                w
                for w in windows_of(await self._windows(), entry)
                if w.handle not in before
            ]

        appeared = await wait_for(self.ctx, new_windows) or []
        handles = [w.handle for w in appeared]
        undo = self.token(
            "apps.open",
            {"launched": True, "app": entry.name, "handles": handles},
            f"close {entry.name}",
        )
        return ok(
            f"Opened {entry.name}.",
            output={"app": entry.name, "handles": handles, "launched": True},
            undo=undo,
            verified=bool(appeared),
        )

    @undoer("apps.open")
    async def undo_open(self, data: dict[str, Any]) -> ActionResult:
        wm = self.ctx.backend.windows
        app = str(data.get("app", "the app"))
        if not data.get("launched"):
            prev = data.get("prev_focus")
            if prev and await self.ctx.call(wm.get_window, int(prev)):
                await self.ctx.call(wm.focus, int(prev))
                fg = await self.ctx.call(wm.foreground)
                return ok("Switched back.", verified=fg == int(prev))
            return ok("Nothing to switch back to.", verified=None)
        handles = [int(h) for h in data.get("handles") or []]
        alive = [h for h in handles if await self.ctx.call(wm.get_window, h)]
        for h in alive:
            await self.ctx.call(wm.close, h)

        async def all_gone() -> bool:
            for h in alive:
                if await self.ctx.call(wm.get_window, h):
                    return False
            return True

        gone = await wait_for(self.ctx, all_gone)
        msg = f"Closed {app}." if gone else f"Asked {app} to close."
        return ok(msg, verified=bool(gone) if alive else None)

    @tool("apps.close")
    async def close(self, args: dict[str, Any]) -> ActionResult:
        spoken = arg_str(args, "name")
        windows, label = await find_windows(self.ctx, spoken)
        wm = self.ctx.backend.windows
        for w in windows:
            await self.ctx.call(wm.close, w.handle)
        handles = [w.handle for w in windows]

        async def remaining() -> list[int]:
            left = [h for h in handles if await self.ctx.call(wm.get_window, h)]
            return [] if left else [0]  # truthy when everything closed

        done = bool(await wait_for(self.ctx, remaining))
        if done:
            return ok(f"Closed {label}.", output={"closed": handles}, verified=True)
        return ok(
            f"Asked {label} to close; it may be waiting for you to save.",
            output={"closed": []},
            verified=False,
        )

    @tool("apps.list")
    async def list_apps(self, args: dict[str, Any]) -> ActionResult:
        groups: dict[str, list[WindowInfo]] = {}
        for w in await self._windows():
            groups.setdefault(w.app or w.exe_stem or "Unknown", []).append(w)
        rows = [
            {
                "app": app,
                "windows": len(ws),
                "titles": [w.title for w in ws],
                "pids": sorted({w.pid for w in ws}),
            }
            for app, ws in groups.items()
        ]
        if not rows:
            return ok("No apps are open.", output=[])
        return ok(f"Open: {human_list([r['app'] for r in rows])}.", output=rows)


__all__ = ["AppsProvider"]

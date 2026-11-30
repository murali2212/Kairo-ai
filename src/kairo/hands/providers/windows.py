"""``windows.*``: place/snap, layouts, minimize/maximize, show desktop, list."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from kairo.assistant.contracts import ActionResult
from kairo.hands.api import (
    ErrorCode,
    HandsError,
    Monitor,
    Rect,
    WindowInfo,
    WindowState,
)
from kairo.hands.geometry import (
    describe_monitor,
    describe_position,
    monitor_for_rect,
    normalize_position,
    parse_rect,
    select_monitor,
    snap_rect,
)
from kairo.hands.providers.base import (
    Provider,
    arg_list,
    arg_str,
    bad,
    fail,
    human_list,
    ok,
    tool,
    undoer,
)
from kairo.hands.providers.targets import find_windows

RECT_TOLERANCE = 4  # px: DPI rounding and DWM frame quirks


class WindowsProvider(Provider):
    group = "windows"

    # -- helpers -------------------------------------------------------------

    async def _snapshot(self, win: WindowInfo) -> dict[str, Any]:
        wm = self.ctx.backend.windows
        placement = await self.ctx.call(wm.get_placement, win.handle)
        return {
            "handle": win.handle,
            "app": win.app,
            "placement": placement,
            "rect": win.rect.as_list(),
            "state": win.state.value,
        }

    async def _monitor(
        self, spec: Any, current_rect: Rect
    ) -> tuple[Monitor, list[Monitor]]:
        monitors: list[Monitor] = await self.ctx.call(self.ctx.backend.windows.monitors)
        if not monitors:
            raise HandsError(ErrorCode.NO_DEVICE, "I can't see any screens.")
        current = monitor_for_rect(monitors, current_rect)
        try:
            return select_monitor(monitors, spec or None, current), monitors
        except LookupError as exc:
            raise HandsError(ErrorCode.NOT_FOUND, str(exc)) from None

    async def _place_one(
        self, win: WindowInfo, position: Any, monitor_spec: Any, label: str
    ) -> tuple[str, bool]:
        """Place ``win``. Returns (phrase for the message, verified)."""
        wm = self.ctx.backend.windows
        mon, monitors = await self._monitor(monitor_spec, win.rect)
        canonical: Optional[str] = None
        if isinstance(position, str):
            try:
                canonical = normalize_position(position)
            except ValueError:
                try:
                    rect = parse_rect(position, mon.work if monitor_spec else None)
                except ValueError:
                    raise bad(f"I don't know the position {position!r}.") from None
        elif position is None:
            raise bad("I need a position, like left or right.")
        else:
            try:
                rect = parse_rect(position, mon.work if monitor_spec else None)
            except ValueError as exc:
                raise bad(str(exc)) from None
        where = (
            describe_monitor(mon, monitors)
            if (monitor_spec or len(monitors) > 1)
            else ""
        )
        if canonical == "full":
            await self.ctx.call(wm.move, win.handle, mon.work)
            await self.ctx.call(wm.set_state, win.handle, WindowState.MAXIMIZED)
            after = await self.ctx.call(wm.get_window, win.handle)
            verified = bool(
                after
                and after.state is WindowState.MAXIMIZED
                and monitor_for_rect(monitors, after.rect).index == mon.index
            )
            phrase = f"full screen on {where}" if where else "full screen"
            return phrase, verified
        if canonical is not None:
            rect = snap_rect(canonical, mon.work, win.rect)
        await self.ctx.call(wm.move, win.handle, rect)
        after = await self.ctx.call(wm.get_window, win.handle)
        verified = bool(
            after
            and after.state is WindowState.NORMAL
            and after.rect.close_to(rect, RECT_TOLERANCE)
        )
        if canonical is not None:
            phrase = describe_position(canonical)
            phrase = f"the {phrase}" if canonical != "center" else "the center"
            phrase += f" of {where}" if where else ""
        else:
            phrase = f"{rect.width}x{rect.height} at {rect.x},{rect.y}"
        return phrase, verified

    async def _restore(self, data: Mapping[str, Any]) -> ActionResult:
        wm = self.ctx.backend.windows
        records = list(data.get("windows") or [])
        restored, missing, verified = [], [], True
        for rec in reversed(records):  # back to front keeps the z-order
            handle = int(rec["handle"])
            if not await self.ctx.call(wm.get_window, handle):
                missing.append(str(rec.get("app") or "a window"))
                continue
            await self.ctx.call(wm.set_placement, handle, rec["placement"])
            after = await self.ctx.call(wm.get_window, handle)
            want_state = WindowState(rec.get("state", "normal"))
            good = bool(after and after.state is want_state)
            if good and want_state is not WindowState.MINIMIZED and after:
                good = after.rect.close_to(Rect.from_seq(rec["rect"]), RECT_TOLERANCE)
            verified = verified and good
            restored.append(str(rec.get("app") or "the window"))
        focus = data.get("focus")
        if focus and await self.ctx.call(wm.get_window, int(focus)):
            await self.ctx.call(wm.focus, int(focus))
        if not restored:
            return fail(
                ErrorCode.STALE, "Those windows are gone, so there's nothing to undo."
            )
        msg = (
            "Put the windows back." if len(restored) > 1 else f"Put {restored[0]} back."
        )
        if missing:
            msg += f" {human_list(missing)} closed in the meantime."
        return ok(msg, verified=verified)

    # -- tools -----------------------------------------------------------------

    @tool("windows.place")
    async def place(self, args: dict[str, Any]) -> ActionResult:
        windows, label = await find_windows(
            self.ctx, arg_str(args, "app", required=False)
        )
        win = windows[0]
        snap = await self._snapshot(win)
        phrase, verified = await self._place_one(
            win, args.get("position"), args.get("monitor"), label
        )
        after = await self.ctx.call(self.ctx.backend.windows.get_window, win.handle)
        return ok(
            f"Moved {label} to {phrase}.",
            output=after.summary() if after else None,
            undo=self.token("windows.place", {"windows": [snap]}, f"move {label} back"),
            verified=verified,
        )

    @undoer("windows.place")
    async def undo_place(self, data: dict[str, Any]) -> ActionResult:
        return await self._restore(data)

    @tool("windows.layout")
    async def layout(self, args: dict[str, Any]) -> ActionResult:
        items = arg_list(args, "items")
        if len(items) > 12:
            raise bad("That's too many windows for one layout (12 at most).")
        used: set[int] = set()
        snaps: list[dict[str, Any]] = []
        placed: list[str] = []
        problems: list[str] = []
        all_verified = True
        for item in items:
            if not isinstance(item, Mapping):
                raise bad("Each layout item needs an app and a position.")
            spoken = str(item.get("app") or "")
            try:
                windows, label = await find_windows(self.ctx, spoken)
                free = [w for w in windows if w.handle not in used] or windows
                win = free[0]
                snap = await self._snapshot(win)
                phrase, verified = await self._place_one(
                    win, item.get("position"), item.get("monitor"), label
                )
            except HandsError as exc:
                problems.append(exc.message)
                continue
            used.add(win.handle)
            snaps.append(snap)
            placed.append(f"{label} to {phrase}")
            all_verified = all_verified and verified
        undo = (
            self.token("windows.layout", {"windows": snaps}, "undo the layout")
            if snaps
            else None
        )
        if not placed:
            return fail(ErrorCode.FAILED, " ".join(problems) or "Nothing was placed.")
        message = f"Moved {human_list(placed)}."
        if problems:
            result = fail(ErrorCode.FAILED, message + " " + " ".join(problems))
            result.undo, result.verified = undo, False
            return result
        return ok(message, undo=undo, verified=all_verified)

    @undoer("windows.layout")
    async def undo_layout(self, data: dict[str, Any]) -> ActionResult:
        return await self._restore(data)

    async def _set_state(
        self, tool_name: str, args: dict[str, Any], state: WindowState, verb: str
    ) -> ActionResult:
        windows, label = await find_windows(
            self.ctx, arg_str(args, "app", required=False)
        )
        win = windows[0]
        snap = await self._snapshot(win)
        wm = self.ctx.backend.windows
        await self.ctx.call(wm.set_state, win.handle, state)
        after = await self.ctx.call(wm.get_window, win.handle)
        return ok(
            f"{verb} {label}.",
            output=after.summary() if after else None,
            undo=self.token(tool_name, {"windows": [snap]}, f"restore {label}"),
            verified=bool(after and after.state is state),
        )

    @tool("windows.minimize")
    async def minimize(self, args: dict[str, Any]) -> ActionResult:
        return await self._set_state(
            "windows.minimize", args, WindowState.MINIMIZED, "Minimized"
        )

    @undoer("windows.minimize")
    async def undo_minimize(self, data: dict[str, Any]) -> ActionResult:
        return await self._restore(data)

    @tool("windows.maximize")
    async def maximize(self, args: dict[str, Any]) -> ActionResult:
        return await self._set_state(
            "windows.maximize", args, WindowState.MAXIMIZED, "Maximized"
        )

    @undoer("windows.maximize")
    async def undo_maximize(self, data: dict[str, Any]) -> ActionResult:
        return await self._restore(data)

    @tool("windows.show_desktop")
    async def show_desktop(self, args: dict[str, Any]) -> ActionResult:
        wm = self.ctx.backend.windows
        windows: list[WindowInfo] = await self.ctx.call(wm.list_windows)
        focus = await self.ctx.call(wm.foreground)
        visible = [w for w in windows if w.state is not WindowState.MINIMIZED]
        snaps = [await self._snapshot(w) for w in visible]
        for w in visible:
            await self.ctx.call(wm.set_state, w.handle, WindowState.MINIMIZED)
        after = {w.handle: w for w in await self.ctx.call(wm.list_windows)}
        verified = all(
            after[w.handle].state is WindowState.MINIMIZED
            for w in visible
            if w.handle in after
        )
        return ok(
            "Here's the desktop." if visible else "The desktop is already clear.",
            output={"minimized": [w.handle for w in visible]},
            undo=self.token(
                "windows.show_desktop",
                {"windows": snaps, "focus": focus},
                "bring the windows back",
            ),
            verified=verified,
        )

    @undoer("windows.show_desktop")
    async def undo_show_desktop(self, data: dict[str, Any]) -> ActionResult:
        if not data.get("windows"):
            return ok("Nothing to bring back.", verified=True)
        return await self._restore(data)

    @tool("windows.list")
    async def list_windows(self, args: dict[str, Any]) -> ActionResult:
        wm = self.ctx.backend.windows
        windows: list[WindowInfo] = await self.ctx.call(wm.list_windows)
        monitors: list[Monitor] = await self.ctx.call(wm.monitors)
        rows = []
        for w in windows:
            row = w.summary()
            if monitors:
                mon = monitor_for_rect(monitors, w.rect)
                row["monitor"] = describe_monitor(mon, monitors).removeprefix("the ")
            rows.append(row)
        if not rows:
            return ok("No windows are open.", output=[])
        n = len(rows)
        return ok(f"{n} window{'s' if n != 1 else ''} open.", output=rows)


__all__ = ["WindowsProvider"]

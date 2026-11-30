"""``clipboard.*``, ``input.*`` and ``uia.*``: talking to the focused app."""

from __future__ import annotations

from typing import Any, Optional

from kairo.assistant.contracts import ActionResult
from kairo.hands.api import ErrorCode, HandsError, Monitor, UIElement
from kairo.hands.keys import parse_hotkey
from kairo.hands.providers.base import (
    Provider,
    arg_number,
    arg_str,
    arg_text,
    bad,
    ok,
    tool,
    undoer,
)
from kairo.hands.providers.targets import find_windows
from kairo.hands.uia_query import match_rank, parse_ref, parse_uia_query

MAX_CLIPBOARD = 1_000_000
MAX_TYPE = 20_000


def _preview(text: str, n: int = 60) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= n else flat[: n - 1] + "…"


class ClipboardProvider(Provider):
    group = "clipboard"

    @tool("clipboard.read")
    async def read(self, args: dict[str, Any]) -> ActionResult:
        text = await self.ctx.call(self.ctx.backend.clipboard.get_text)
        if not text:
            return ok("The clipboard has no text.", output="")
        return ok(f"The clipboard says: {_preview(text)}", output=text)

    @tool("clipboard.write")
    async def write(self, args: dict[str, Any]) -> ActionResult:
        text = arg_text(args, "text", max_len=MAX_CLIPBOARD)
        clip = self.ctx.backend.clipboard
        previous: Optional[str] = await self.ctx.call(clip.get_text)
        await self.ctx.call(clip.set_text, text)
        back = await self.ctx.call(clip.get_text)
        return ok(
            "Copied to the clipboard.",
            undo=self.token(
                "clipboard.write",
                {"previous": previous, "written_len": len(text)},
                "restore the clipboard",
            ),
            verified=back == text,
        )

    @undoer("clipboard.write")
    async def undo_write(self, data: dict[str, Any]) -> ActionResult:
        previous = data.get("previous")
        clip = self.ctx.backend.clipboard
        await self.ctx.call(clip.set_text, previous)
        back = await self.ctx.call(clip.get_text)
        return ok(
            "Restored the clipboard.", verified=(back or None) == (previous or None)
        )


class InputProvider(Provider):
    group = "input"

    @tool("input.type")
    async def type(self, args: dict[str, Any]) -> ActionResult:
        text = arg_text(args, "text", max_len=MAX_TYPE)
        if not text:
            raise bad("What should I type?")
        await self.ctx.call(self.ctx.backend.input.type_text, text)
        return ok("Typed it.", output={"chars": len(text)})

    @tool("input.hotkey")
    async def hotkey(self, args: dict[str, Any]) -> ActionResult:
        raw = arg_str(args, "keys")
        try:
            chords = parse_hotkey(raw)
        except ValueError as exc:
            raise bad(f"I can't press that: {exc}.") from None
        await self.ctx.call(self.ctx.backend.input.press_chords, chords)
        said = ", ".join(
            "+".join(p.title() if len(p) > 1 else p.upper() for p in str(c).split("+"))
            for c in chords
        )
        return ok(f"Pressed {said}.", output={"keys": [str(c) for c in chords]})

    @tool("input.click")
    async def click(self, args: dict[str, Any]) -> ActionResult:
        button = (arg_str(args, "button", required=False) or "left").lower()
        if button not in ("left", "right", "middle"):
            raise bad("Use the left, right or middle button.")
        count = int(arg_number(args, "count", lo=1, hi=3) or 1)
        ref = arg_str(args, "element", required=False)
        label = ""
        if ref:
            el: Optional[UIElement] = await self.ctx.call(self.ctx.backend.uia.get, ref)
            if el is None:
                raise HandsError(ErrorCode.STALE, "That element is gone; look again.")
            if el.rect is None or el.rect.area == 0:
                raise HandsError(
                    ErrorCode.NOT_SUPPORTED, f"{el.name or 'That'} isn't on screen."
                )
            x, y = el.rect.center
            label = el.name
        else:
            xv = arg_number(args, "x", lo=-100_000, hi=100_000, signed=True)
            yv = arg_number(args, "y", lo=-100_000, hi=100_000, signed=True)
            if xv is None or yv is None:
                raise bad("Give x and y, or a UI element.")
            x, y = int(xv), int(yv)
        monitors: list[Monitor] = await self.ctx.call(self.ctx.backend.windows.monitors)
        if monitors and not any(m.bounds.contains(x, y) for m in monitors):
            raise bad(f"{x},{y} is off screen.")
        await self.ctx.call(
            self.ctx.backend.input.click, x, y, button=button, count=count
        )
        what = label or f"{x},{y}"
        verb = {1: "Clicked", 2: "Double-clicked", 3: "Triple-clicked"}[count]
        if button != "left":
            verb = f"{button.title()}-clicked"
        return ok(f"{verb} {what}.", output={"x": x, "y": y, "button": button})


class UiaProvider(Provider):
    group = "uia"

    @tool("uia.find")
    async def find(self, args: dict[str, Any]) -> ActionResult:
        windows, label = await find_windows(
            self.ctx, arg_str(args, "app", required=False)
        )
        query = parse_uia_query(arg_str(args, "query", required=False))
        limit = int(arg_number(args, "limit", lo=1, hi=200) or 25)
        found: list[UIElement] = await self.ctx.call(
            self.ctx.backend.uia.find, windows[0].handle, query, limit
        )
        found.sort(key=lambda e: match_rank(e, query))
        rows = [e.summary() for e in found[:limit]]
        if not rows:
            return ok(f"Nothing like that in {label}.", output=[])
        names = ", ".join(f"{r['name'] or r['role']}" for r in rows[:3])
        n = len(rows)
        return ok(f"Found {n} in {label}: {names}{'…' if n > 3 else ''}.", output=rows)

    @tool("uia.invoke")
    async def invoke(self, args: dict[str, Any]) -> ActionResult:
        ref = arg_str(args, "element")
        try:
            parse_ref(ref)
        except ValueError as exc:
            raise bad(str(exc)) from None
        uia = self.ctx.backend.uia
        el: Optional[UIElement] = await self.ctx.call(uia.get, ref)
        if el is None:
            raise HandsError(ErrorCode.STALE, "That element is gone; look again.")
        if not el.enabled:
            raise HandsError(ErrorCode.FAILED, f"{el.name or 'That'} is disabled.")
        name = el.name or el.role
        if "value" in args and args["value"] is not None:
            value = str(args["value"])
            await self.ctx.call(uia.set_value, ref, value)
            after = await self.ctx.call(uia.get, ref)
            return ok(
                f"Filled in {name}.",
                output={"ref": ref},
                verified=bool(after and after.value == value),
            )
        how = await self.ctx.call(uia.invoke, ref)
        return ok(f"Pressed {name}.", output={"ref": ref, "pattern": how})


__all__ = ["ClipboardProvider", "InputProvider", "UiaProvider"]

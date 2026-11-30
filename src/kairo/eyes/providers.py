"""Tool providers for ``overlay.draw``, ``overlay.clear``, ``screen.capture``
and ``screen.ocr``.

``overlay.draw`` publishes :data:`Topic.DRAW` events with the
docs/ui-protocol.md payload ``{"commands": [DrawCommand...], "replace": bool}``.
Teach-me sessions advance on ``overlay.step`` and end on ``overlay.done``;
the core publishes both on the bus when the overlay calls them, and the
provider subscribes when it is given the ``bus``.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from typing import Any, Awaitable, Callable, Mapping, Sequence

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    Action,
    ActionResult,
    ActionSpec,
    DrawCommand,
    DrawKind,
    Topic,
)
from kairo.eyes.capture import Capture, CaptureError, ScreenCapturer
from kairo.eyes.draw.specs import SEQUENCE_TYPES, build_commands
from kairo.eyes.draw.teach import StepSequence, explain, session_of, steps
from kairo.eyes.draw.validate import DrawError, command_to_wire, normalize_frame
from kairo.eyes.geometry import GeometryError, Rect, VirtualDesktop, parse_rect
from kairo.eyes.ocr import OcrEngine, OcrError

__all__ = ["OverlayProvider", "Publish", "ScreenProvider"]

logger = logging.getLogger(__name__)

Publish = Callable[[str, Mapping[str, Any]], Any]
DesktopFn = Callable[[], VirtualDesktop]
_DESKTOP_CACHE_S = 5.0


async def _maybe_await(value: Any) -> None:
    if inspect.isawaitable(value):
        await value


def _fail(message: str, started: float) -> ActionResult:
    return ActionResult(
        ok=False,
        message=message,
        error=message,
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


# ---------------------------------------------------------------------------
# Screen
# ---------------------------------------------------------------------------


class ScreenProvider:
    """``screen.capture`` and ``screen.ocr`` (both L0, read-only)."""

    def __init__(self, capture: ScreenCapturer, ocr: OcrEngine | None) -> None:
        self.capture = capture
        self.ocr = ocr

    def specs(self) -> Sequence[ActionSpec]:
        return [TOOL_CATALOG["screen.capture"], TOOL_CATALOG["screen.ocr"]]

    async def grab(self, args: Mapping[str, Any]) -> Capture:
        target = args.get("target", "screen")
        if target == "screen":
            monitor = args.get("monitor")
            return await self.capture.capture_screen(monitor)
        if target == "window":
            return await self.capture.capture_window(args.get("window"))
        if target == "region":
            if args.get("rect") is None:
                raise CaptureError("target 'region' needs a 'rect'")
            return await self.capture.capture_region(parse_rect(args["rect"]))
        raise CaptureError("target must be screen, window or region")

    async def find_text(self, text: str, args: Mapping[str, Any] | None = None) -> Rect:
        """Screen rectangle of the first occurrence of ``text`` (via OCR)."""
        if self.ocr is None:
            raise OcrError("no OCR engine is available")
        shot = await self.grab(args or {})
        result = await self.ocr.recognize(shot.png, origin=shot.origin)
        hits = result.find(text)
        if not hits:
            raise OcrError(f"I couldn't find '{text}' on screen")
        return hits[0]

    async def run(self, action: Action) -> ActionResult:
        started = time.perf_counter()
        args = action.args
        try:
            if action.tool == "screen.capture":
                shot = await self.grab(args)
                w, h = shot.size
                return ActionResult(
                    ok=True,
                    message=f"Captured the {shot.target} ({w}x{h}).",
                    output=shot.to_output(),
                    elapsed_ms=(time.perf_counter() - started) * 1000.0,
                )
            if action.tool == "screen.ocr":
                if self.ocr is None:
                    return _fail("Reading the screen needs an OCR engine.", started)
                shot = await self.grab(args)
                result = await self.ocr.recognize(shot.png, origin=shot.origin)
                output = result.to_dict()
                output["rect"] = shot.rect.to_dict()
                query = args.get("find")
                if isinstance(query, str) and query.strip():
                    output["matches"] = [r.to_dict() for r in result.find(query)]
                n = len(result.words)
                return ActionResult(
                    ok=True,
                    message=f"Read {n} word{'s' if n != 1 else ''} on screen.",
                    output=output,
                    elapsed_ms=(time.perf_counter() - started) * 1000.0,
                )
        except (CaptureError, OcrError, GeometryError) as exc:
            return _fail(str(exc), started)
        return _fail(f"unknown tool {action.tool}", started)


# ---------------------------------------------------------------------------
# Overlay
# ---------------------------------------------------------------------------


class OverlayProvider:
    """``overlay.draw`` / ``overlay.clear`` publishing ``ui.draw`` events."""

    def __init__(
        self,
        publish: Publish | None,
        desktop: DesktopFn,
        *,
        screen: ScreenProvider | None = None,
        bus: Any = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []
        self._publish = publish
        self._desktop_fn = desktop
        self._desktop: tuple[float, VirtualDesktop] | None = None
        self._screen = screen
        self._clock = clock
        self._sleep = sleep
        self.active: dict[str, tuple[dict[str, Any], float | None]] = {}
        self.teach: StepSequence | None = None
        self.teach_index = 0
        self._explain_task: asyncio.Task[None] | None = None
        if bus is not None and hasattr(bus, "subscribe"):
            bus.subscribe(
                ["overlay.step", "overlay.done"], self.on_ui_event, name="eyes"
            )

    def specs(self) -> Sequence[ActionSpec]:
        return [TOOL_CATALOG["overlay.draw"], TOOL_CATALOG["overlay.clear"]]

    # -- helpers -------------------------------------------------------------

    def desktop(self) -> VirtualDesktop:
        now = self._clock()
        if self._desktop is None or now - self._desktop[0] > _DESKTOP_CACHE_S:
            try:
                self._desktop = (now, self._desktop_fn())
            except Exception as exc:  # noqa: BLE001 - fall back to one screen
                logger.warning(
                    "monitor layout unavailable (%s); assuming 1920x1080", exc
                )
                self._desktop = (now, VirtualDesktop.single())
        return self._desktop[1]

    async def emit(
        self, commands: Sequence[DrawCommand], *, replace: bool
    ) -> list[str]:
        """Validate a frame and publish it as one ``ui.draw`` event."""
        frame = normalize_frame(commands, self.desktop())
        wire = [command_to_wire(c) for c in frame]
        payload = {"commands": wire, "replace": replace}
        now = self._clock()
        if replace:
            self.active.clear()
        for cmd in wire:
            if cmd["kind"] == DrawKind.CLEAR.value:
                ids = cmd["data"].get("ids") or list(self.active)
                for i in ids:
                    self.active.pop(i, None)
                continue
            ttl = cmd["ttl_ms"]
            self.active[cmd["id"]] = (cmd, now + ttl / 1000.0 if ttl else None)
        self.published.append((Topic.DRAW.value, payload))
        if self._publish is not None:
            await _maybe_await(self._publish(Topic.DRAW, payload))
        return [c["id"] for c in wire]

    def active_ids(self) -> list[str]:
        now = self._clock()
        for key, (_, expires) in list(self.active.items()):
            if expires is not None and expires <= now:
                del self.active[key]
        return list(self.active)

    async def _resolve_targets(self, specs: list[Any]) -> list[Any]:
        out = []
        for spec in specs:
            if (
                isinstance(spec, Mapping)
                and spec.get("target_text")
                and "target" not in spec
            ):
                if self._screen is None:
                    raise OcrError("finding text on screen needs screen capture")
                rect = await self._screen.find_text(str(spec["target_text"]))
                spec = {**spec, "target": rect}
                spec.pop("target_text")
            out.append(spec)
        return out

    def _cancel_explain(self) -> None:
        if self._explain_task is not None and not self._explain_task.done():
            self._explain_task.cancel()
        self._explain_task = None

    # -- tools ---------------------------------------------------------------

    async def run(self, action: Action) -> ActionResult:
        started = time.perf_counter()
        try:
            if action.tool == "overlay.draw":
                return await self._draw(action.args, started)
            if action.tool == "overlay.clear":
                ids = action.args.get("ids") or []
                await self.clear(ids)
                what = f"{len(ids)} drawing(s)" if ids else "the screen"
                return ActionResult(
                    ok=True,
                    message=f"Cleared {what}.",
                    output={"cleared": ids or "all"},
                    elapsed_ms=(time.perf_counter() - started) * 1000.0,
                )
        except (DrawError, GeometryError, OcrError, CaptureError) as exc:
            return _fail(f"I couldn't draw that: {exc}", started)
        return _fail(f"unknown tool {action.tool}", started)

    async def _draw(self, args: Mapping[str, Any], started: float) -> ActionResult:
        raw = args.get("commands")
        if isinstance(raw, Mapping):
            raw = [raw]
        if not isinstance(raw, list) or not raw:
            raise DrawError("'commands' must be a non-empty list")
        replace = args.get("replace", True)
        if not isinstance(replace, bool):
            raise DrawError("'replace' must be true or false")
        if (
            len(raw) == 1
            and isinstance(raw[0], Mapping)
            and raw[0].get("type") in SEQUENCE_TYPES
        ):
            return await self._sequence(raw[0], started)
        specs = await self._resolve_targets(list(raw))
        commands = build_commands(specs, screen=self.desktop())
        self._cancel_explain()
        if replace:
            self.teach = None
        ids = await self.emit(commands, replace=replace)
        n = len(ids)
        return ActionResult(
            ok=True,
            message=f"Drew {n} item{'s' if n != 1 else ''} on screen.",
            output={"ids": ids, "count": n, "replace": replace},
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    async def _sequence(self, spec: Mapping[str, Any], started: float) -> ActionResult:
        self._cancel_explain()
        desk = self.desktop()
        if spec["type"] == "steps":
            items = spec.get("steps")
            if not isinstance(items, list):
                raise DrawError("'steps' must be a list")
            items = [
                {**i, "target": await self._screen_find(i["target_text"])}
                if isinstance(i, Mapping) and i.get("target_text") and "target" not in i
                else i
                for i in items
            ]
            self.teach = steps(items, screen=desk, color=spec.get("color", "#7c5cff"))
            self.teach_index = 0
            await self.emit(self.teach.frame(0), replace=True)
            return ActionResult(
                ok=True,
                message=f"Showing step 1 of {self.teach.total}.",
                output={"session": self.teach.session_id, "total": self.teach.total},
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )
        frames = explain(spec.get("frames") or [], screen=desk)
        self.teach = None
        await self.emit(frames[0].commands, replace=True)
        self._explain_task = asyncio.ensure_future(self._play(frames))
        return ActionResult(
            ok=True,
            message=f"Explaining in {len(frames)} steps.",
            output={"say": [f.say for f in frames], "frames": len(frames)},
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    async def _screen_find(self, text: str) -> Rect:
        if self._screen is None:
            raise OcrError("finding text on screen needs screen capture")
        return await self._screen.find_text(text)

    async def _play(self, frames: list[Any]) -> None:
        for prev, frame in zip(frames, frames[1:]):
            await self._sleep(prev.hold_ms / 1000.0)
            await self.emit(frame.commands, replace=False)

    async def clear(self, ids: Sequence[str] = ()) -> None:
        self._cancel_explain()
        if not ids:
            self.teach = None
        cmd = DrawCommand(kind=DrawKind.CLEAR, data={"ids": list(ids)} if ids else {})
        await self.emit([cmd], replace=not ids)

    # -- UI feedback ---------------------------------------------------------

    async def on_ui_event(self, topic: str, payload: Mapping[str, Any]) -> None:
        """Bus handler for ``overlay.step`` / ``overlay.done`` from the overlay."""
        if topic == "overlay.step":
            await self.step(str(payload.get("direction", "")))
        elif topic == "overlay.done":
            await self.done(str(payload.get("id", "")))

    async def step(self, direction: str) -> bool:
        """Move the teach-me session; returns False when there is none."""
        if self.teach is None or direction not in ("next", "back"):
            return False
        if direction == "next" and self.teach_index + 1 >= self.teach.total:
            await self.clear()
            return True
        delta = 1 if direction == "next" else -1
        self.teach_index = min(max(self.teach_index + delta, 0), self.teach.total - 1)
        await self.emit(self.teach.frame(self.teach_index), replace=True)
        return True

    async def done(self, drawing_id: str) -> None:
        """The overlay finished or closed ``drawing_id``."""
        if self.teach is not None and session_of(drawing_id) == self.teach.session_id:
            ids = list(self.active)
            self.teach = None
            self.active.clear()
            if ids:
                cmd = DrawCommand(kind=DrawKind.CLEAR, data={"ids": ids})
                await self.emit([cmd], replace=False)
            return
        self.active.pop(drawing_id, None)

"""Validation and normalisation of :class:`DrawCommand` for the overlay.

Everything that reaches the overlay passes through :func:`normalize_frame`.
Structural problems (unknown kind, wrong point count, non-finite numbers,
bad chart data, unreadable colour) raise :class:`DrawError`; cosmetic
problems are fixed: coordinates are clamped onto the virtual desktop, labels
are cleaned and truncated, widths and TTLs are clamped.

Point conventions on the wire (virtual-desktop pixels):

==============  =========================================================
kind            ``points``
==============  =========================================================
arrow           ``[x_start, y_start, x_tip, y_tip]``
circle          ``[x1, y1, x2, y2]``: bounding box of the ellipse
box/highlight   ``[x1, y1, x2, y2]``
text            ``[x, y]`` (top-left) or ``[x1, y1, x2, y2]`` (wrap box)
path            ``[x1, y1, x2, y2, ...]``: at least two points
chart/diagram   ``[x1, y1, x2, y2]``: the card the content is drawn in
step            ``[x1, y1, x2, y2]``: the callout card
clear           ``[]``; ``data.ids`` lists ids to remove (empty = all)
==============  =========================================================
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import replace
from typing import Any, Iterable, Mapping

from kairo.assistant.contracts import DrawCommand, DrawKind, new_id
from kairo.eyes.geometry import Point, Rect, VirtualDesktop

__all__ = [
    "DEFAULT_COLOR",
    "DrawError",
    "MAX_COMMANDS_PER_FRAME",
    "MAX_LABEL_CHARS",
    "clean_text",
    "command_from_wire",
    "command_to_wire",
    "normalize_color",
    "normalize_command",
    "normalize_frame",
]

DEFAULT_COLOR = "#7c5cff"
MAX_COMMANDS_PER_FRAME = 64
MAX_LABEL_CHARS = 160
MAX_STEP_TEXT_CHARS = 500
MAX_TITLE_CHARS = 80
MAX_PATH_POINTS = 1000
MAX_TTL_MS = 10 * 60 * 1000
MIN_WIDTH, MAX_WIDTH = 1.0, 24.0
MAX_ID_CHARS = 64

_RECT_KINDS = {
    DrawKind.CIRCLE,
    DrawKind.BOX,
    DrawKind.HIGHLIGHT,
    DrawKind.CHART,
    DrawKind.DIAGRAM,
    DrawKind.STEP,
}
_CARD_KINDS = {DrawKind.CHART, DrawKind.DIAGRAM, DrawKind.STEP}
_ID_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
_HEX_RE = re.compile(
    r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$"
)
_NAMED_COLORS = {
    "kairo": "#7c5cff",
    "purple": "#7c5cff",
    "violet": "#8b5cf6",
    "red": "#ef4444",
    "orange": "#f97316",
    "amber": "#f59e0b",
    "yellow": "#facc15",
    "green": "#22c55e",
    "teal": "#14b8a6",
    "cyan": "#06b6d4",
    "blue": "#3b82f6",
    "pink": "#ec4899",
    "white": "#ffffff",
    "black": "#000000",
    "gray": "#9ca3af",
    "grey": "#9ca3af",
}


class DrawError(ValueError):
    """A drawing request that cannot be shown."""


def normalize_color(value: Any) -> str:
    """Return ``#rrggbb`` or ``#rrggbbaa`` (lowercase) for hex or named colours."""
    if not isinstance(value, str) or not value.strip():
        raise DrawError("color must be a non-empty string")
    text = value.strip().lower()
    if text in _NAMED_COLORS:
        return _NAMED_COLORS[text]
    if not _HEX_RE.match(text):
        raise DrawError(f"unsupported color {value!r}: use #rgb, #rrggbb or a name")
    digits = text[1:]
    if len(digits) in (3, 4):
        digits = "".join(ch * 2 for ch in digits)
    if len(digits) == 8 and digits.endswith("ff"):
        digits = digits[:6]
    return "#" + digits


def clean_text(value: Any, limit: int = MAX_LABEL_CHARS) -> str:
    """Strip control characters, collapse whitespace, truncate with an ellipsis."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise DrawError("text must be a string")
    chars = [
        " " if ch in "\t\r\n" else ch
        for ch in value
        if ch in "\t\r\n" or unicodedata.category(ch)[0] != "C"
    ]
    text = " ".join("".join(chars).split())
    if len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DrawError(f"{name} must be a number")
    out = float(value)
    if not math.isfinite(out):
        raise DrawError(f"{name} must be finite")
    return out


def _check_points(kind: DrawKind, raw: Iterable[Any]) -> list[float]:
    pts = [_number(v, "points") for v in raw]
    n = len(pts)
    if kind == DrawKind.CLEAR:
        return []
    if kind == DrawKind.ARROW and n != 4:
        raise DrawError("arrow needs points [x_start, y_start, x_tip, y_tip]")
    if kind in _RECT_KINDS and n != 4:
        raise DrawError(f"{kind.value} needs points [x1, y1, x2, y2]")
    if kind == DrawKind.TEXT and n not in (2, 4):
        raise DrawError("text needs points [x, y] or [x1, y1, x2, y2]")
    if kind == DrawKind.PATH:
        if n < 4 or n % 2:
            raise DrawError("path needs at least two points as [x1, y1, x2, y2, ...]")
        if n > 2 * MAX_PATH_POINTS:
            raise DrawError(f"path has more than {MAX_PATH_POINTS} points")
    return pts


def _clamp_points(
    kind: DrawKind, pts: list[float], desktop: VirtualDesktop
) -> list[float]:
    if not pts:
        return pts
    if kind in _RECT_KINDS or (kind == DrawKind.TEXT and len(pts) == 4):
        rect = Rect.from_corners(*pts)
        if kind in _CARD_KINDS or kind == DrawKind.TEXT:
            # Cards must be fully visible: move them onto one monitor.
            rect = desktop.monitor_for(rect).rect.fit(rect)
        else:
            clipped = rect.intersection(desktop.bounds)
            rect = clipped if clipped is not None else desktop.bounds.fit(rect)
        if rect.w < 1 or rect.h < 1:
            c = desktop.clamp_point(rect.center)
            rect = desktop.monitor_for(Rect(c.x, c.y, 0, 0)).rect.fit(
                Rect(c.x - 0.5, c.y - 0.5, max(rect.w, 1), max(rect.h, 1))
            )
        return [_r(v) for v in rect.corners()]
    out: list[float] = []
    for i in range(0, len(pts), 2):
        p = desktop.clamp_point(Point(pts[i], pts[i + 1]))
        out += [_r(p.x), _r(p.y)]
    return out


def _r(v: float) -> float:
    return round(v, 2)


def _check_id(value: Any) -> str:
    if value is None or value == "":
        return new_id("draw_")
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise DrawError("id must be 1-64 chars of letters, digits, _ . : -")
    return value


def _check_step(data: Mapping[str, Any]) -> dict[str, Any]:
    index, total = data.get("index"), data.get("total")
    for name, v in (("index", index), ("total", total)):
        if isinstance(v, bool) or not isinstance(v, int):
            raise DrawError(f"step {name} must be an integer")
    assert isinstance(index, int) and isinstance(total, int)
    if not 1 <= total <= 50 or not 1 <= index <= total:
        raise DrawError("step needs 1 <= index <= total <= 50 (index is 1-based)")
    text = clean_text(data.get("text", ""), MAX_STEP_TEXT_CHARS)
    if not text:
        raise DrawError("step text must not be empty")
    return {"index": index, "total": total, "text": text}


def _check_clear(data: Mapping[str, Any]) -> dict[str, Any]:
    ids = data.get("ids", [])
    if not isinstance(ids, (list, tuple)) or not all(
        isinstance(i, str) and _ID_RE.match(i) for i in ids
    ):
        raise DrawError("clear ids must be a list of drawing ids")
    return {"ids": list(ids)} if ids else {}


def _check_data(cmd_kind: DrawKind, data: Any, rect: Rect | None) -> dict[str, Any]:
    if data is None:
        data = {}
    if not isinstance(data, Mapping):
        raise DrawError("data must be an object")
    if cmd_kind == DrawKind.CHART:
        from kairo.eyes.draw.chart import validate_chart_data

        return validate_chart_data(data)
    if cmd_kind == DrawKind.DIAGRAM:
        from kairo.eyes.draw.diagram import validate_diagram_data

        return validate_diagram_data(data, rect)
    if cmd_kind == DrawKind.STEP:
        return _check_step(data)
    if cmd_kind == DrawKind.CLEAR:
        return _check_clear(data)
    return {}


def normalize_command(
    cmd: DrawCommand | Mapping[str, Any], desktop: VirtualDesktop
) -> DrawCommand:
    """Validate one command and return a normalised copy."""
    if isinstance(cmd, Mapping):
        cmd = command_from_wire(cmd)
    if not isinstance(cmd, DrawCommand):
        raise DrawError("expected a DrawCommand or a dict")
    try:
        kind = DrawKind(cmd.kind)
    except ValueError as exc:
        raise DrawError(f"unknown drawing kind {cmd.kind!r}") from exc
    pts = _clamp_points(kind, _check_points(kind, cmd.points), desktop)
    rect = Rect.from_corners(*pts) if len(pts) == 4 and kind != DrawKind.ARROW else None
    ttl = _number(cmd.ttl_ms, "ttl_ms")
    return replace(
        cmd,
        id=_check_id(cmd.id),
        kind=kind,
        points=pts,
        label=clean_text(cmd.label, MAX_LABEL_CHARS),
        color=normalize_color(cmd.color),
        width=_r(min(max(_number(cmd.width, "width"), MIN_WIDTH), MAX_WIDTH)),
        ttl_ms=int(min(max(ttl, 0), MAX_TTL_MS)),
        data=_check_data(kind, cmd.data, rect),
    )


def normalize_frame(
    commands: Iterable[DrawCommand | Mapping[str, Any]], desktop: VirtualDesktop
) -> list[DrawCommand]:
    """Validate a whole frame: limits the count and rejects duplicate ids."""
    out = [normalize_command(c, desktop) for c in commands]
    if len(out) > MAX_COMMANDS_PER_FRAME:
        raise DrawError(f"at most {MAX_COMMANDS_PER_FRAME} drawings per frame")
    seen: set[str] = set()
    for cmd in out:
        if cmd.id in seen:
            raise DrawError(f"duplicate drawing id {cmd.id!r}")
        seen.add(cmd.id)
    return out


_WIRE_KEYS = {"id", "kind", "points", "label", "color", "width", "ttl_ms", "data"}


def command_from_wire(raw: Mapping[str, Any]) -> DrawCommand:
    """Build a :class:`DrawCommand` from its JSON form (unknown keys rejected)."""
    extra = set(raw) - _WIRE_KEYS
    if extra:
        raise DrawError(f"unknown drawing fields: {', '.join(sorted(extra))}")
    if "kind" not in raw:
        raise DrawError("drawing needs a 'kind'")
    points = raw.get("points", [])
    if not isinstance(points, (list, tuple)):
        raise DrawError("points must be a list of numbers")
    return DrawCommand(
        kind=raw["kind"],
        points=list(points),
        label=raw.get("label", "") or "",
        color=raw.get("color", DEFAULT_COLOR) or DEFAULT_COLOR,
        width=raw.get("width", 4.0),
        ttl_ms=raw.get("ttl_ms", 0),
        data=raw.get("data") or {},
        id=raw.get("id") or new_id("draw_"),
    )


def command_to_wire(cmd: DrawCommand) -> dict[str, Any]:
    """JSON form used in the ``ui.draw`` payload (docs/ui-protocol.md)."""
    return {
        "id": cmd.id,
        "kind": DrawKind(cmd.kind).value,
        "points": list(cmd.points),
        "label": cmd.label,
        "color": cmd.color,
        "width": cmd.width,
        "ttl_ms": cmd.ttl_ms,
        "data": cmd.data,
    }

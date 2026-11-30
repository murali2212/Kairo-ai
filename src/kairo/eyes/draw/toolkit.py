"""High-level builders that return validated :class:`DrawCommand` objects.

Every builder takes ``screen=``: a :class:`VirtualDesktop` (the monitor under
the target is used), a :class:`Rect`, or ``None`` (a single 1920x1080 screen).
Results are already normalised, so they can be published as they are.
"""

from __future__ import annotations

import math
from typing import Any, Literal, Mapping, Sequence, Union

from kairo.assistant.contracts import DrawCommand, DrawKind, new_id
from kairo.eyes.draw.layout import measure_text, place_arrow, place_box
from kairo.eyes.draw.validate import (
    DEFAULT_COLOR,
    MAX_LABEL_CHARS,
    DrawError,
    clean_text,
    normalize_command,
)
from kairo.eyes.geometry import Rect, VirtualDesktop, parse_point, parse_target

__all__ = [
    "LABEL_FONT_PX",
    "Screen",
    "arrow_to",
    "box",
    "chart",
    "circle",
    "desktop_for",
    "diagram",
    "highlight",
    "label",
    "path",
    "screen_rect",
]

Screen = Union[VirtualDesktop, Rect, None]
LABEL_FONT_PX = 16.0
LABEL_PAD_X, LABEL_PAD_Y = 12.0, 8.0
LABEL_MAX_WIDTH = 320.0


def desktop_for(screen: Screen) -> VirtualDesktop:
    if isinstance(screen, VirtualDesktop):
        return screen
    if isinstance(screen, Rect):
        from kairo.eyes.geometry import Monitor

        return VirtualDesktop((Monitor(screen, primary=True, name="1"),))
    return VirtualDesktop.single()


def screen_rect(screen: Screen, near: Rect) -> Rect:
    """The monitor rectangle a drawing about ``near`` should stay on."""
    if isinstance(screen, Rect):
        return screen
    return desktop_for(screen).monitor_for(near).rect


def _finish(
    kind: DrawKind,
    points: list[float],
    screen: Screen,
    *,
    label: str = "",
    color: str = DEFAULT_COLOR,
    width: float = 4.0,
    ttl_ms: int = 0,
    data: Mapping[str, Any] | None = None,
    id: str | None = None,
) -> DrawCommand:
    cmd = DrawCommand(
        kind=kind,
        points=points,
        label=label,
        color=color,
        width=width,
        ttl_ms=ttl_ms,
        data=dict(data or {}),
        id=id or new_id(f"{kind.value}_"),
    )
    return normalize_command(cmd, desktop_for(screen))


def arrow_to(
    target: Any,
    *,
    from_point: Any = None,
    screen: Screen = None,
    label: str = "",
    color: str = DEFAULT_COLOR,
    width: float = 5.0,
    ttl_ms: int = 0,
    length: float = 140.0,
    id: str | None = None,
) -> DrawCommand:
    """Arrow pointing at a rect or point.

    The start is chosen on the most open side of the target, stays on the
    target's monitor, and the shaft never covers the target.
    """
    rect = parse_target(target)
    start = parse_point(from_point) if from_point is not None else None
    placed = place_arrow(
        rect, screen_rect(screen, rect), from_point=start, length=length
    )
    return _finish(
        DrawKind.ARROW,
        placed.points(),
        screen,
        label=label,
        color=color,
        width=width,
        ttl_ms=ttl_ms,
        id=id,
    )


def circle(
    target: Any,
    *,
    screen: Screen = None,
    label: str = "",
    color: str = DEFAULT_COLOR,
    width: float = 4.0,
    ttl_ms: int = 0,
    id: str | None = None,
) -> DrawCommand:
    """Ellipse that encloses the whole target (corners included)."""
    rect = parse_target(target)
    # An ellipse with semi-axes sqrt(2) * half-size passes through the corners.
    w = rect.w * math.sqrt(2) + 16
    h = rect.h * math.sqrt(2) + 16
    c = rect.center
    oval = Rect(c.x - w / 2, c.y - h / 2, w, h)
    return _finish(
        DrawKind.CIRCLE,
        oval.corners(),
        screen,
        label=label,
        color=color,
        width=width,
        ttl_ms=ttl_ms,
        id=id,
    )


def box(
    target: Any,
    *,
    screen: Screen = None,
    label: str = "",
    color: str = DEFAULT_COLOR,
    width: float = 3.0,
    ttl_ms: int = 0,
    pad: float = 6.0,
    id: str | None = None,
) -> DrawCommand:
    rect = parse_target(target).inflate(pad)
    return _finish(
        DrawKind.BOX,
        rect.corners(),
        screen,
        label=label,
        color=color,
        width=width,
        ttl_ms=ttl_ms,
        id=id,
    )


def highlight(
    target: Any,
    *,
    screen: Screen = None,
    color: str = "#facc15",
    ttl_ms: int = 0,
    pad: float = 4.0,
    id: str | None = None,
) -> DrawCommand:
    """Soft pulsing glow over the target (the overlay animates it)."""
    rect = parse_target(target).inflate(pad)
    return _finish(
        DrawKind.HIGHLIGHT,
        rect.corners(),
        screen,
        color=color,
        width=2.0,
        ttl_ms=ttl_ms,
        id=id,
    )


def label_size(text: str, max_width: float = LABEL_MAX_WIDTH) -> tuple[float, float]:
    box_ = measure_text(text, font_px=LABEL_FONT_PX, max_width=max_width)
    return (box_.width + 2 * LABEL_PAD_X + 2, box_.height + 2 * LABEL_PAD_Y)


def label(
    text: str,
    *,
    near: Any,
    screen: Screen = None,
    avoid: Sequence[Rect] = (),
    prefer: Sequence[str] = ("below", "above", "right", "left"),
    color: str = DEFAULT_COLOR,
    ttl_ms: int = 0,
    id: str | None = None,
) -> DrawCommand:
    """Text label in a box placed beside ``near``, inside the screen edges."""
    clean = clean_text(text, MAX_LABEL_CHARS)
    if not clean:
        raise DrawError("label text must not be empty")
    anchor = parse_target(near)
    placed = place_box(
        label_size(clean),
        anchor,
        screen_rect(screen, anchor),
        avoid=avoid,
        prefer=prefer,
    )
    return _finish(
        DrawKind.TEXT,
        placed.corners(),
        screen,
        label=clean,
        color=color,
        ttl_ms=ttl_ms,
        id=id,
    )


def path(
    points: Sequence[Any],
    *,
    screen: Screen = None,
    color: str = DEFAULT_COLOR,
    width: float = 4.0,
    ttl_ms: int = 0,
    id: str | None = None,
) -> DrawCommand:
    """Freehand polyline through ``points`` (``[(x, y), ...]``)."""
    flat: list[float] = []
    for p in points:
        pt = parse_point(p)
        flat += [pt.x, pt.y]
    return _finish(
        DrawKind.PATH, flat, screen, color=color, width=width, ttl_ms=ttl_ms, id=id
    )


def _default_card(screen: Screen, size: tuple[float, float]) -> Rect:
    desk = desktop_for(screen)
    mon = screen if isinstance(screen, Rect) else desk.primary.rect
    w, h = min(size[0], mon.w - 80), min(size[1], mon.h - 80)
    return Rect(mon.x2 - w - 40, mon.y + 40, w, h)


def chart(
    type: Literal["bar", "line", "pie"],
    labels: Sequence[Any],
    series: Sequence[Mapping[str, Any]] | Sequence[float],
    title: str = "",
    *,
    at: Any = None,
    screen: Screen = None,
    color: str = DEFAULT_COLOR,
    ttl_ms: int = 0,
    id: str | None = None,
) -> DrawCommand:
    """A chart card. ``series`` may be a bare list of numbers (one series)."""
    if series and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in series
    ):
        series = [{"name": title or "Values", "values": list(series)}]
    rect = parse_target(at) if at is not None else _default_card(screen, (520, 320))
    return _finish(
        DrawKind.CHART,
        rect.corners(),
        screen,
        color=color,
        ttl_ms=ttl_ms,
        data={
            "type": type,
            "title": title,
            "labels": list(labels),
            "series": list(series),
        },
        id=id,
    )


def diagram(
    nodes: Sequence[Any],
    edges: Sequence[Any] = (),
    *,
    title: str = "",
    at: Any = None,
    direction: Literal["LR", "TB"] = "LR",
    screen: Screen = None,
    color: str = DEFAULT_COLOR,
    ttl_ms: int = 0,
    id: str | None = None,
) -> DrawCommand:
    """A node-and-edge diagram card, laid out automatically (layered)."""
    n = max(len(nodes), 1)
    size = (min(260 + 150 * n, 1100), min(200 + 40 * n, 640))
    rect = parse_target(at) if at is not None else _default_card(screen, size)
    data: dict[str, Any] = {
        "nodes": list(nodes),
        "edges": list(edges),
        "direction": direction,
    }
    if title:
        data["title"] = title
    return _finish(
        DrawKind.DIAGRAM,
        rect.corners(),
        screen,
        color=color,
        ttl_ms=ttl_ms,
        data=data,
        id=id,
    )

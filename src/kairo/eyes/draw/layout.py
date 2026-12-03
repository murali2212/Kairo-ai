"""Text measurement and placement of arrows and boxes on screen.

Text metrics are a deterministic approximation of a sans-serif UI font (Segoe
UI / Inter class). The overlay renderer uses the same font size and wraps
inside the boxes computed here, so labels never overflow their box by more
than a few pixels.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from typing import Sequence

from kairo.eyes.geometry import Point, Rect

__all__ = [
    "ArrowPlacement",
    "TextBox",
    "measure_text",
    "node_size",
    "place_arrow",
    "place_box",
]

LINE_HEIGHT = 1.35
_NARROW = set("il.,:;'!|`ijtf()[]{} ")
_WIDE = set("mwMW@%&")


def _char_em(ch: str) -> float:
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1.0
    if ch == " ":
        return 0.28
    if ch in _NARROW:
        return 0.32
    if ch in _WIDE:
        return 0.86
    if ch.isupper():
        return 0.66
    if ch.isdigit():
        return 0.56
    return 0.53


def text_width(text: str, font_px: float) -> float:
    return sum(_char_em(ch) for ch in text) * font_px


@dataclass(frozen=True, slots=True)
class TextBox:
    lines: tuple[str, ...]
    width: float
    height: float


def measure_text(
    text: str, *, font_px: float = 16.0, max_width: float = 360.0
) -> TextBox:
    """Greedy word wrap at ``max_width``; returns the wrapped lines and size."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split():
            candidate = f"{current} {word}" if current else word
            if current and text_width(candidate, font_px) > max_width:
                lines.append(current)
                current = word
            else:
                current = candidate
            # Hard-break single words that are longer than a line.
            while text_width(current, font_px) > max_width and len(current) > 1:
                cut = len(current)
                while cut > 1 and text_width(current[:cut], font_px) > max_width:
                    cut -= 1
                lines.append(current[:cut])
                current = current[cut:]
        lines.append(current)
    lines = [ln for ln in lines if ln] or [""]
    width = max(text_width(ln, font_px) for ln in lines)
    return TextBox(tuple(lines), width, len(lines) * font_px * LINE_HEIGHT)


def node_size(label: str) -> tuple[float, float]:
    """Diagram node box size; the overlay renderer uses the same formula."""
    width = text_width(label, 14.0) + 28.0
    return (min(max(width, 72.0), 220.0), 40.0)


# ---------------------------------------------------------------------------
# Arrow placement
# ---------------------------------------------------------------------------

_SQ = 1 / math.sqrt(2)
# Direction from the target towards the arrow's start, in preference order:
# diagonals read as "pointing at" rather than "underlining" a control.
_DIRECTIONS: tuple[tuple[float, float], ...] = (
    (-_SQ, _SQ),  # from lower-left
    (_SQ, _SQ),  # from lower-right
    (-_SQ, -_SQ),  # from upper-left
    (_SQ, -_SQ),  # from upper-right
    (-1.0, 0.0),
    (1.0, 0.0),
    (0.0, 1.0),
    (0.0, -1.0),
)


@dataclass(frozen=True, slots=True)
class ArrowPlacement:
    start: Point
    tip: Point
    fits: bool  # False when the target leaves no room and the arrow is a fallback

    def points(self) -> list[float]:
        return [self.start.x, self.start.y, self.tip.x, self.tip.y]


def _exit_distance(p: Point, d: tuple[float, float], area: Rect) -> float:
    """Distance along ``d`` from ``p`` to the boundary of ``area``."""
    dist = math.inf
    dx, dy = d
    if dx > 0:
        dist = min(dist, (area.x2 - p.x) / dx)
    elif dx < 0:
        dist = min(dist, (area.x - p.x) / dx)
    if dy > 0:
        dist = min(dist, (area.y2 - p.y) / dy)
    elif dy < 0:
        dist = min(dist, (area.y - p.y) / dy)
    return dist


def _boundary_point(rect: Rect, d: tuple[float, float]) -> Point:
    c = rect.center
    hw, hh = rect.w / 2, rect.h / 2
    t = math.inf
    if d[0]:
        t = min(t, hw / abs(d[0]))
    if d[1]:
        t = min(t, hh / abs(d[1]))
    return Point(c.x + d[0] * t, c.y + d[1] * t)


def place_arrow(
    target: Rect,
    screen: Rect,
    *,
    from_point: Point | None = None,
    length: float = 140.0,
    min_length: float = 40.0,
    gap: float = 10.0,
    margin: float = 16.0,
) -> ArrowPlacement:
    """Pick start and tip for an arrow pointing at ``target``.

    The tip stops ``gap`` px outside the target, the start stays at least
    ``margin`` px inside ``screen``, and the shaft never crosses the target.
    Of the eight compass directions, the one with the most open space wins
    (capped at ``length``); ties go to the diagonals.
    """
    clipped = target.intersection(screen)
    if clipped is None:
        c = screen.clamp_point(target.center)
        clipped = Rect(c.x, c.y, 0, 0)
    halo = clipped.inflate(gap)

    if from_point is not None:
        start = screen.clamp_point(from_point)
        if halo.contains(start):
            return ArrowPlacement(start, clipped.center, False)
        c = clipped.center
        vx, vy = start.x - c.x, start.y - c.y
        norm = math.hypot(vx, vy)
        tip = _boundary_point(halo, (vx / norm, vy / norm))
        return ArrowPlacement(start, screen.clamp_point(tip), True)

    inner = screen.inflate(-margin)
    best: tuple[tuple[float, float, float], Point, Point] | None = None
    for rank, d in enumerate(_DIRECTIONS):
        tip = _boundary_point(halo, d)
        if not screen.contains(tip):
            continue
        free = _exit_distance(tip, d, inner)
        if free <= 0:
            continue
        run = min(free, length)
        key = (round(run, 1), -rank, free)
        start = Point(tip.x + d[0] * run, tip.y + d[1] * run)
        if best is None or key > best[0]:
            best = (key, start, tip)
    if best is not None and best[0][0] >= min_length:
        return ArrowPlacement(best[1], best[2], True)
    if best is not None:
        return ArrowPlacement(best[1], best[2], False)
    # The target fills the screen: point at its centre from its own inside.
    tip = clipped.center
    run = min(length, max(min(clipped.w, clipped.h) / 3, 1.0))
    start = screen.clamp_point(Point(tip.x - run * _SQ, tip.y + run * _SQ))
    return ArrowPlacement(start, tip, False)


# ---------------------------------------------------------------------------
# Box placement (labels, cards)
# ---------------------------------------------------------------------------

_SIDES = ("below", "above", "right", "left")


def _candidate(side: str, w: float, h: float, near: Rect, gap: float) -> Rect:
    c = near.center
    if side == "below":
        return Rect(c.x - w / 2, near.y2 + gap, w, h)
    if side == "above":
        return Rect(c.x - w / 2, near.y - gap - h, w, h)
    if side == "right":
        return Rect(near.x2 + gap, c.y - h / 2, w, h)
    return Rect(near.x - gap - w, c.y - h / 2, w, h)


def _push_past(box: Rect, blocker: Rect, side: str, gap: float) -> Rect:
    if side == "below":
        return Rect(box.x, blocker.y2 + gap, box.w, box.h)
    if side == "above":
        return Rect(box.x, blocker.y - gap - box.h, box.w, box.h)
    if side == "right":
        return Rect(blocker.x2 + gap, box.y, box.w, box.h)
    return Rect(blocker.x - gap - box.w, box.y, box.w, box.h)


def place_box(
    size: tuple[float, float],
    near: Rect,
    screen: Rect,
    *,
    gap: float = 12.0,
    margin: float = 8.0,
    avoid: Sequence[Rect] = (),
    prefer: Sequence[str] = _SIDES,
) -> Rect:
    """Place a ``size`` box beside ``near``, fully on ``screen``.

    Each side in ``prefer`` is tried; the box slides along the side to stay
    on screen. The first placement that overlaps neither ``near`` nor any
    ``avoid`` rect wins; otherwise the one with the least overlap.
    """
    area = screen.inflate(-margin)
    w, h = min(size[0], area.w), min(size[1], area.h)
    blockers = [near, *avoid]
    best: tuple[float, int, Rect] | None = None
    for rank, side in enumerate(list(prefer) + [s for s in _SIDES if s not in prefer]):
        box = area.fit(_candidate(side, w, h, near, gap))
        for _ in range(len(blockers)):
            hit = next((b for b in blockers if box.intersects(b)), None)
            if hit is None:
                break
            box = area.fit(_push_past(box, hit, side, gap))
        overlap = sum(
            (box.intersection(b).area if box.intersection(b) else 0.0) for b in blockers
        )
        if overlap == 0:
            return box
        if best is None or (overlap, rank) < (best[0], best[1]):
            best = (overlap, rank, box)
    assert best is not None
    return best[2]

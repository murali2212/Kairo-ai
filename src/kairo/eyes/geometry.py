"""Virtual-desktop geometry: rectangles, monitors and clamping.

All coordinates are **virtual-desktop pixels**: the Windows coordinate space
that spans every monitor. The primary monitor's top-left is ``(0, 0)``;
monitors to the left of or above it have negative coordinates.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "GeometryError",
    "Monitor",
    "Point",
    "Rect",
    "VirtualDesktop",
    "bounding_rect",
    "parse_point",
    "parse_rect",
    "parse_target",
]


class GeometryError(ValueError):
    """Raised for malformed points or rectangles."""


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GeometryError(f"{name} must be a number, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise GeometryError(f"{name} must be finite")
    return out


@dataclass(frozen=True, slots=True)
class Point:
    x: float
    y: float

    def __iter__(self):  # allows ``x, y = point``
        yield self.x
        yield self.y


@dataclass(frozen=True, slots=True)
class Rect:
    """Axis-aligned rectangle; ``w`` and ``h`` are never negative."""

    x: float
    y: float
    w: float
    h: float

    def __post_init__(self) -> None:
        for name in ("x", "y", "w", "h"):
            _finite(getattr(self, name), name)
        if self.w < 0 or self.h < 0:
            raise GeometryError("rect width and height must be >= 0")

    @classmethod
    def from_corners(cls, x1: float, y1: float, x2: float, y2: float) -> "Rect":
        return cls(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))

    @classmethod
    def around(cls, point: Point, radius: float = 0.0) -> "Rect":
        return cls(point.x - radius, point.y - radius, 2 * radius, 2 * radius)

    @property
    def x2(self) -> float:
        return self.x + self.w

    @property
    def y2(self) -> float:
        return self.y + self.h

    @property
    def center(self) -> Point:
        return Point(self.x + self.w / 2, self.y + self.h / 2)

    @property
    def area(self) -> float:
        return self.w * self.h

    def corners(self) -> list[float]:
        """Flat ``[x1, y1, x2, y2]`` as used by ``DrawCommand.points``."""
        return [self.x, self.y, self.x2, self.y2]

    def contains(self, p: Point, *, strict: bool = False) -> bool:
        if strict:
            return self.x < p.x < self.x2 and self.y < p.y < self.y2
        return self.x <= p.x <= self.x2 and self.y <= p.y <= self.y2

    def contains_rect(self, other: "Rect") -> bool:
        return (
            other.x >= self.x
            and other.y >= self.y
            and other.x2 <= self.x2
            and other.y2 <= self.y2
        )

    def intersects(self, other: "Rect") -> bool:
        """True when the interiors overlap (touching edges do not count)."""
        return (
            self.x < other.x2
            and other.x < self.x2
            and self.y < other.y2
            and other.y < self.y2
        )

    def intersection(self, other: "Rect") -> "Rect | None":
        x1, y1 = max(self.x, other.x), max(self.y, other.y)
        x2, y2 = min(self.x2, other.x2), min(self.y2, other.y2)
        if x2 <= x1 or y2 <= y1:
            return None
        return Rect(x1, y1, x2 - x1, y2 - y1)

    def union(self, other: "Rect") -> "Rect":
        x1, y1 = min(self.x, other.x), min(self.y, other.y)
        x2, y2 = max(self.x2, other.x2), max(self.y2, other.y2)
        return Rect(x1, y1, x2 - x1, y2 - y1)

    def inflate(self, d: float) -> "Rect":
        """Grow by ``d`` on every side (shrink for negative ``d``, never below 0)."""
        w = max(0.0, self.w + 2 * d)
        h = max(0.0, self.h + 2 * d)
        cx, cy = self.center
        return Rect(cx - w / 2, cy - h / 2, w, h)

    def translate(self, dx: float, dy: float) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def clamp_point(self, p: Point) -> Point:
        return Point(min(max(p.x, self.x), self.x2), min(max(p.y, self.y), self.y2))

    def fit(self, other: "Rect") -> "Rect":
        """Move ``other`` (and shrink it if needed) so it lies inside ``self``."""
        w, h = min(other.w, self.w), min(other.h, self.h)
        x = min(max(other.x, self.x), self.x2 - w)
        y = min(max(other.y, self.y), self.y2 - h)
        return Rect(x, y, w, h)

    def to_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}


@dataclass(frozen=True, slots=True)
class Monitor:
    """One display in virtual-desktop pixels."""

    rect: Rect
    scale: float = 1.0  # DPI scale factor (1.0 = 96 dpi)
    primary: bool = False
    name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "rect": self.rect.to_dict(),
            "scale": self.scale,
            "primary": self.primary,
            "name": self.name,
        }


@dataclass(frozen=True, slots=True)
class VirtualDesktop:
    """The set of monitors that make up the Windows virtual desktop."""

    monitors: tuple[Monitor, ...]

    def __post_init__(self) -> None:
        if not self.monitors:
            raise GeometryError("a virtual desktop needs at least one monitor")

    @classmethod
    def single(cls, width: float = 1920, height: float = 1080) -> "VirtualDesktop":
        return cls((Monitor(Rect(0, 0, width, height), primary=True, name="1"),))

    @property
    def bounds(self) -> Rect:
        rect = self.monitors[0].rect
        for mon in self.monitors[1:]:
            rect = rect.union(mon.rect)
        return rect

    @property
    def primary(self) -> Monitor:
        for mon in self.monitors:
            if mon.primary:
                return mon
        return self.monitors[0]

    def monitor_at(self, p: Point) -> Monitor:
        """Monitor containing ``p``, or the nearest one for points in a gap."""
        for mon in self.monitors:
            if mon.rect.contains(p):
                return mon
        return min(self.monitors, key=lambda m: _distance_to_rect(p, m.rect))

    def monitor_for(self, rect: Rect) -> Monitor:
        """Monitor with the largest overlap with ``rect`` (nearest if none)."""
        best, best_area = None, 0.0
        for mon in self.monitors:
            inter = mon.rect.intersection(rect)
            if inter is not None and inter.area > best_area:
                best, best_area = mon, inter.area
        return best if best is not None else self.monitor_at(rect.center)

    def clamp_point(self, p: Point) -> Point:
        """Clamp onto the nearest monitor (not just the bounding box)."""
        return self.monitor_at(p).rect.clamp_point(p)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bounds": self.bounds.to_dict(),
            "monitors": [m.to_dict() for m in self.monitors],
        }


def _distance_to_rect(p: Point, r: Rect) -> float:
    dx = max(r.x - p.x, 0.0, p.x - r.x2)
    dy = max(r.y - p.y, 0.0, p.y - r.y2)
    return math.hypot(dx, dy)


def parse_point(value: Any) -> Point:
    """Accept ``Point``, ``(x, y)``, ``[x, y]`` or ``{"x":..,"y":..}``."""
    if isinstance(value, Point):
        return value
    if isinstance(value, Mapping):
        return Point(_finite(value.get("x"), "x"), _finite(value.get("y"), "y"))
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if len(value) != 2:
            raise GeometryError("a point needs exactly 2 numbers")
        return Point(_finite(value[0], "x"), _finite(value[1], "y"))
    raise GeometryError(f"cannot read a point from {type(value).__name__}")


def parse_rect(value: Any) -> Rect:
    """Accept ``Rect``, ``{"x","y","w","h"}``, ``{"x1","y1","x2","y2"}``,
    ``{"left","top","right","bottom"}`` or ``[x1, y1, x2, y2]`` (corners)."""
    if isinstance(value, Rect):
        return value
    if isinstance(value, Mapping):
        if "w" in value or "width" in value:
            return Rect(
                _finite(value.get("x"), "x"),
                _finite(value.get("y"), "y"),
                _non_negative(value.get("w", value.get("width")), "w"),
                _non_negative(value.get("h", value.get("height")), "h"),
            )
        if "x1" in value:
            return Rect.from_corners(
                *(_finite(value.get(k), k) for k in ("x1", "y1", "x2", "y2"))
            )
        if "left" in value:
            return Rect.from_corners(
                *(_finite(value.get(k), k) for k in ("left", "top", "right", "bottom"))
            )
        raise GeometryError("rect needs x/y/w/h, x1/y1/x2/y2 or left/top/right/bottom")
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if len(value) != 4:
            raise GeometryError("a rect needs exactly 4 numbers [x1, y1, x2, y2]")
        return Rect.from_corners(*(_finite(v, "rect") for v in value))
    raise GeometryError(f"cannot read a rect from {type(value).__name__}")


def _non_negative(value: Any, name: str) -> float:
    out = _finite(value, name)
    if out < 0:
        raise GeometryError(f"{name} must be >= 0")
    return out


def parse_target(value: Any) -> Rect:
    """A target is a rect, or a point (treated as a zero-size rect)."""
    if isinstance(value, Rect):
        return value
    if isinstance(value, Point):
        return Rect(value.x, value.y, 0, 0)
    if isinstance(value, Mapping) and set(value) <= {"x", "y"}:
        p = parse_point(value)
        return Rect(p.x, p.y, 0, 0)
    if (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes))
        and len(value) == 2
    ):
        p = parse_point(value)
        return Rect(p.x, p.y, 0, 0)
    return parse_rect(value)


def bounding_rect(points: Iterable[Point]) -> Rect:
    pts = list(points)
    if not pts:
        raise GeometryError("no points")
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    return Rect.from_corners(min(xs), min(ys), max(xs), max(ys))

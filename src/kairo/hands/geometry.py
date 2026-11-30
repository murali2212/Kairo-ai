"""Pure window-snapping and monitor-selection geometry.

Everything here is side-effect free and OS-neutral so it is unit- and
property-tested on Linux. All rects are in virtual-desktop physical pixels.

Tiles are computed with integer floor division on shared fractional edges, so
adjacent tiles (left/right halves, the three thirds, the four quarters) always
meet exactly: no gap and no overlap, whatever the work-area size.
"""

from __future__ import annotations

import re
from fractions import Fraction
from typing import Any, Mapping, Optional, Sequence

from kairo.hands.api import Monitor, Rect

F = Fraction

# canonical position -> (left, top, right, bottom) as fractions of the work area
TILES: dict[str, tuple[Fraction, Fraction, Fraction, Fraction]] = {
    "full": (F(0), F(0), F(1), F(1)),
    "left": (F(0), F(0), F(1, 2), F(1)),
    "right": (F(1, 2), F(0), F(1), F(1)),
    "top": (F(0), F(0), F(1), F(1, 2)),
    "bottom": (F(0), F(1, 2), F(1), F(1)),
    "top-left": (F(0), F(0), F(1, 2), F(1, 2)),
    "top-right": (F(1, 2), F(0), F(1), F(1, 2)),
    "bottom-left": (F(0), F(1, 2), F(1, 2), F(1)),
    "bottom-right": (F(1, 2), F(1, 2), F(1), F(1)),
    "left-third": (F(0), F(0), F(1, 3), F(1)),
    "center-third": (F(1, 3), F(0), F(2, 3), F(1)),
    "right-third": (F(2, 3), F(0), F(1), F(1)),
    "left-two-thirds": (F(0), F(0), F(2, 3), F(1)),
    "right-two-thirds": (F(1, 3), F(0), F(1), F(1)),
}
CENTER = "center"
POSITIONS: tuple[str, ...] = (*TILES, CENTER)

_DESCRIPTIONS = {
    "full": "full screen",
    "left": "left half",
    "right": "right half",
    "top": "top half",
    "bottom": "bottom half",
    "top-left": "top-left quarter",
    "top-right": "top-right quarter",
    "bottom-left": "bottom-left quarter",
    "bottom-right": "bottom-right quarter",
    "left-third": "left third",
    "center-third": "middle third",
    "right-third": "right third",
    "left-two-thirds": "left two thirds",
    "right-two-thirds": "right two thirds",
    "center": "center",
}

_ALIASES = {
    "maximize": "full",
    "maximized": "full",
    "max": "full",
    "fullscreen": "full",
    "full-screen": "full",
    "whole": "full",
    "whole-screen": "full",
    "middle": "center",
    "centre": "center",
    "centered": "center",
    "upper-left": "top-left",
    "upper-right": "top-right",
    "lower-left": "bottom-left",
    "lower-right": "bottom-right",
    "left-top": "top-left",
    "right-top": "top-right",
    "left-bottom": "bottom-left",
    "right-bottom": "bottom-right",
    "first-third": "left-third",
    "middle-third": "center-third",
    "centre-third": "center-third",
    "last-third": "right-third",
    "third-left": "left-third",
    "third-right": "right-third",
    "two-thirds-left": "left-two-thirds",
    "two-thirds-right": "right-two-thirds",
    "left-2-3": "left-two-thirds",
    "right-2-3": "right-two-thirds",
    "left-1-3": "left-third",
    "right-1-3": "right-third",
    "upper": "top",
    "lower": "bottom",
}
_FILLER = {
    "half",
    "quarter",
    "side",
    "of",
    "the",
    "screen",
    "monitor",
    "display",
    "a",
    "on",
}


def normalize_position(value: str) -> str:
    """Map a spoken/LLM position ("Left half", "upper right", "middle third") to a
    canonical name in :data:`POSITIONS`. Raises ``ValueError`` if unknown."""
    text = re.sub(r"[\s_/]+", "-", value.strip().lower())
    text = re.sub(r"[^a-z0-9-]", "", text).strip("-")
    if text in _ALIASES:
        return _ALIASES[text]
    if text in POSITIONS:
        return text
    words = [w for w in text.split("-") if w and w not in _FILLER]
    words = ["thirds" if w == "third" and "two" in words else w for w in words]
    joined = "-".join(words)
    if joined in _ALIASES:
        return _ALIASES[joined]
    if joined in POSITIONS:
        return joined
    if joined.endswith("-thirds") and "two" not in joined:
        joined = joined.removesuffix("s")
    if joined in POSITIONS:
        return joined
    raise ValueError(
        f"unknown position {value!r}; use one of: " + ", ".join(sorted(POSITIONS))
    )


def describe_position(position: str) -> str:
    return _DESCRIPTIONS.get(position, position)


def _edge(origin: int, length: int, frac: Fraction) -> int:
    return origin + (length * frac.numerator) // frac.denominator


def tile_rect(position: str, work: Rect) -> Rect:
    """The rect of a canonical tile position inside ``work``."""
    fl, ft, fr, fb = TILES[position]
    left, right = _edge(work.x, work.width, fl), _edge(work.x, work.width, fr)
    top, bottom = _edge(work.y, work.height, ft), _edge(work.y, work.height, fb)
    return Rect.from_ltrb(left, top, right, bottom)


def center_rect(work: Rect, width: int, height: int) -> Rect:
    """``width x height`` centered in ``work``, shrunk to fit if larger."""
    w, h = max(1, min(width, work.width)), max(1, min(height, work.height))
    return Rect(work.x + (work.width - w) // 2, work.y + (work.height - h) // 2, w, h)


def snap_rect(position: str, work: Rect, current: Optional[Rect] = None) -> Rect:
    """Rect for a canonical position. ``center`` keeps the current size (capped),
    or uses 60 % x 70 % of the work area when the size is unknown or too big."""
    if position == CENTER:
        if current is None or (
            current.width >= work.width and current.height >= work.height
        ):
            return center_rect(work, work.width * 3 // 5, work.height * 7 // 10)
        return center_rect(work, current.width, current.height)
    return tile_rect(position, work)


def parse_rect(value: Any, work: Optional[Rect] = None) -> Rect:
    """Parse an explicit rect: ``[x, y, w, h]``, ``"x,y,w,h"`` or a mapping with
    x/y/width/height (w/h accepted).

    When ``work`` is given, coordinates are relative to its origin, and if every
    number is a float in [0, 1] they are fractions of its size.
    """
    if isinstance(value, Mapping):
        try:
            nums = [
                value["x"],
                value["y"],
                value.get("width", value.get("w")),
                value.get("height", value.get("h")),
            ]
        except KeyError as exc:
            raise ValueError(f"rect is missing {exc.args[0]!r}") from None
    elif isinstance(value, str):
        nums = [p for p in re.split(r"[\s,;x]+", value.strip()) if p]
    elif isinstance(value, Sequence):
        nums = list(value)
    else:
        raise ValueError("rect must be [x, y, width, height]")
    if len(nums) != 4 or any(n is None for n in nums):
        raise ValueError("a rect needs exactly 4 numbers: x, y, width, height")
    try:
        vals = [float(n) for n in nums]
    except (TypeError, ValueError):
        raise ValueError("rect values must be numbers") from None
    if any(v != v or abs(v) > 1e6 for v in vals):  # NaN or absurd
        raise ValueError("rect values are out of range")
    if vals[2] <= 0 or vals[3] <= 0:
        raise ValueError("rect width and height must be positive")
    if work is None:
        return Rect.from_seq(vals)
    fractional = all(0.0 <= v <= 1.0 for v in vals) and any(
        isinstance(n, float) or (isinstance(n, str) and "." in n) for n in nums
    )
    if fractional:
        x0 = work.x + round(vals[0] * work.width)
        y0 = work.y + round(vals[1] * work.height)
        w = max(1, round(vals[2] * work.width))
        return Rect(x0, y0, w, max(1, round(vals[3] * work.height)))
    r = Rect.from_seq(vals)
    return Rect(work.x + r.x, work.y + r.y, r.width, r.height)


def frame_to_window_rect(target: Rect, window: Rect, frame: Rect) -> Rect:
    """Correct for DWM's invisible borders.

    ``SetWindowPos`` takes the *window* rect, which on Windows 10/11 is a few
    pixels larger than the visible *frame* (``DWMWA_EXTENDED_FRAME_BOUNDS``).
    Given the current window and frame rects, return the window rect that puts
    the visible frame exactly at ``target``.
    """
    dl, dt = frame.x - window.x, frame.y - window.y
    dr, db = window.right - frame.right, window.bottom - frame.bottom
    return Rect(
        target.x - dl, target.y - dt, target.width + dl + dr, target.height + dt + db
    )


def monitor_for_rect(monitors: Sequence[Monitor], rect: Rect) -> Monitor:
    """The monitor holding most of ``rect`` (nearest one if it is off-screen),
    like ``MonitorFromWindow(MONITOR_DEFAULTTONEAREST)``."""
    if not monitors:
        raise ValueError("no monitors")
    best = max(monitors, key=lambda m: (m.bounds.intersection(rect), m.primary))
    if best.bounds.intersection(rect) > 0:
        return best
    cx, cy = rect.center

    def dist(m: Monitor) -> int:
        dx = max(m.bounds.x - cx, 0, cx - (m.bounds.right - 1))
        dy = max(m.bounds.y - cy, 0, cy - (m.bounds.bottom - 1))
        return dx * dx + dy * dy

    return min(monitors, key=lambda m: (dist(m), not m.primary))


_CURRENT = {"", "current", "this", "same", "here", "this-one", "current-monitor"}
_INTERNAL = {"laptop", "internal", "built-in", "builtin", "laptop-screen", "notebook"}
_EXTERNAL = {"external", "monitor", "external-monitor", "big", "big-screen", "tv"}
_PRIMARY = {"primary", "main", "main-screen", "primary-monitor"}
_OTHER = {"other", "next", "other-monitor", "other-screen", "second-screen"}
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "one": 1, "two": 2}


def _norm_monitor(spec: str) -> str:
    text = re.sub(r"[\s_]+", "-", spec.strip().lower())
    text = re.sub(r"^(the-)", "", text)
    text = re.sub(r"-(display|screen|monitor)$", "", text) or text
    return text


def select_monitor(
    monitors: Sequence[Monitor], spec: Any, current: Optional[Monitor] = None
) -> Monitor:
    """Resolve a monitor reference.

    Accepts ``laptop``/``internal``, ``external``, ``primary``/``main``,
    ``other``, ``left``/``right`` (by position), a display number (``1``,
    ``"2"``, ``"monitor 2"``, ``"second"``) or part of the monitor's name.
    Empty/``current`` means ``current`` (or the primary). Raises ``LookupError``
    with a user-facing message when nothing matches.
    """
    if not monitors:
        raise LookupError("No monitors were found.")
    primary = next((m for m in monitors if m.primary), monitors[0])
    here = current or primary
    if spec is None or isinstance(spec, bool):
        return here
    if isinstance(spec, (int, float)):
        return _by_number(monitors, int(spec))
    text = _norm_monitor(str(spec))
    if text in _CURRENT:
        return here
    if text in _INTERNAL:
        internal = [m for m in monitors if m.internal]
        if not internal:
            raise LookupError("I can't find a laptop screen on this PC.")
        return internal[0]
    if text in _EXTERNAL:
        return _external(monitors, primary)
    if text in _PRIMARY:
        return primary
    if text in _OTHER:
        others = [m for m in monitors if m.index != here.index]
        if not others:
            raise LookupError("There's only one screen.")
        return others[0]
    if text in ("left", "leftmost", "right", "rightmost"):
        ordered = sorted(monitors, key=lambda m: (m.bounds.x, m.bounds.y))
        return ordered[0] if text.startswith("left") else ordered[-1]
    m = re.fullmatch(r"(?:(?:monitor|display|screen)-?)?#?(\d+)", text)
    if m:
        return _by_number(monitors, int(m.group(1)))
    if text in _ORDINALS:
        return _by_number(monitors, _ORDINALS[text])
    named = [mon for mon in monitors if text.replace("-", " ") in mon.name.lower()]
    if len(named) == 1:
        return named[0]
    raise LookupError(f"I don't know which screen {str(spec)!r} is.")


def _by_number(monitors: Sequence[Monitor], number: int) -> Monitor:
    for m in monitors:
        if m.number == number:
            return m
    raise LookupError(f"There's no screen {number}; this PC has {len(monitors)}.")


def _external(monitors: Sequence[Monitor], primary: Monitor) -> Monitor:
    external = [m for m in monitors if not m.internal]
    if not any(m.internal for m in monitors):
        # Desktop PC: "external" means the extra screen(s), not the main one.
        external = [m for m in monitors if not m.primary] or external
    if not external:
        raise LookupError("There's no external monitor connected.")
    if primary in external:
        return primary
    return max(external, key=lambda m: (m.bounds.area, -m.bounds.x))


def describe_monitor(monitor: Monitor, monitors: Sequence[Monitor]) -> str:
    """A short spoken name: "the laptop screen", "the external monitor", "screen 2"."""
    if len(monitors) == 1:
        return "the screen"
    if monitor.internal:
        return "the laptop screen"
    externals = [m for m in monitors if not m.internal]
    if any(m.internal for m in monitors) and len(externals) == 1:
        return "the external monitor"
    return f"screen {monitor.number}"


__all__ = [
    "CENTER",
    "POSITIONS",
    "TILES",
    "center_rect",
    "describe_monitor",
    "describe_position",
    "frame_to_window_rect",
    "monitor_for_rect",
    "normalize_position",
    "parse_rect",
    "select_monitor",
    "snap_rect",
    "tile_rect",
]

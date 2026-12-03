# ruff: noqa: E501
"""Arrow and label placement, with property-based checks."""

from __future__ import annotations

import math

from hypothesis import given, settings
from hypothesis import strategies as st

from kairo.eyes.draw.layout import measure_text, node_size, place_arrow, place_box
from kairo.eyes.draw.toolkit import arrow_to, circle, label
from kairo.eyes.geometry import Monitor, Point, Rect, VirtualDesktop

GAP, MARGIN, MIN_LEN = 10.0, 16.0, 40.0


def _segment_hits_rect(a: Point, b: Point, r: Rect, steps: int = 200) -> bool:
    for i in range(steps + 1):
        t = i / steps
        p = Point(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t)
        if r.contains(p, strict=True):
            return True
    return False


@st.composite
def screen_and_target(draw):
    sw = draw(st.integers(400, 4000))
    sh = draw(st.integers(300, 2400))
    sx = draw(st.integers(-3000, 3000))
    sy = draw(st.integers(-2000, 2000))
    screen = Rect(sx, sy, sw, sh)
    tw = draw(st.integers(0, sw))
    th = draw(st.integers(0, sh))
    tx = draw(st.integers(sx, sx + sw - tw))
    ty = draw(st.integers(sy, sy + sh - th))
    return screen, Rect(tx, ty, tw, th)


def _room(screen: Rect, t: Rect) -> bool:
    need = GAP + MARGIN + MIN_LEN + 1
    return (
        max(t.x - screen.x, screen.x2 - t.x2, t.y - screen.y, screen.y2 - t.y2) >= need
    )


@settings(max_examples=400, deadline=None)
@given(screen_and_target())
def test_arrow_always_on_screen(case):
    screen, target = case
    placed = place_arrow(target, screen)
    assert screen.contains(placed.start)
    assert screen.contains(placed.tip)


@settings(max_examples=400, deadline=None)
@given(screen_and_target())
def test_arrow_never_starts_inside_or_crosses_target_when_room(case):
    screen, target = case
    if not _room(screen, target):
        return
    placed = place_arrow(target, screen)
    assert placed.fits
    assert not target.contains(placed.start)
    assert not _segment_hits_rect(placed.start, placed.tip, target)
    length = math.dist(tuple(placed.start), tuple(placed.tip))
    assert length >= MIN_LEN - 1e-6
    # The tip stops just outside the target, gap px away from it.
    assert not target.contains(placed.tip, strict=True)


def test_arrow_points_from_the_open_side():
    screen = Rect(0, 0, 1920, 1080)
    # Target hugging the bottom-left corner: arrow must come from upper-right.
    p = place_arrow(Rect(0, 1000, 80, 80), screen)
    assert p.start.x > p.tip.x and p.start.y < p.tip.y
    # Target at the top-right: arrow comes from lower-left.
    p = place_arrow(Rect(1850, 0, 70, 40), screen)
    assert p.start.x < p.tip.x and p.start.y > p.tip.y


def test_arrow_with_from_point_and_huge_target():
    screen = Rect(0, 0, 1000, 800)
    target = Rect(400, 300, 100, 100)
    p = place_arrow(target, screen, from_point=Point(100, 350))
    assert p.start == Point(100, 350)
    assert p.tip.x == target.x - GAP and p.fits
    inside = place_arrow(target, screen, from_point=Point(450, 350))
    assert not inside.fits and inside.tip == target.center
    full = place_arrow(Rect(0, 0, 1000, 800), screen)
    assert not full.fits and screen.contains(full.start)
    off = place_arrow(Rect(5000, 5000, 10, 10), screen)
    assert screen.contains(off.start) and screen.contains(off.tip)


def test_arrow_short_fallback_when_little_room():
    screen = Rect(0, 0, 200, 200)
    p = place_arrow(Rect(20, 20, 160, 160), screen, min_length=40)
    assert not p.fits and screen.contains(p.start)


@settings(max_examples=200, deadline=None)
@given(
    screen_and_target(),
    st.text(
        alphabet=st.characters(categories=["L", "N", "Zs", "P"]),
        min_size=1,
        max_size=120,
    ).filter(str.strip),
)
def test_label_box_stays_on_screen(case, text):
    screen, target = case
    cmd = label(text, near=target, screen=screen)
    box = Rect.from_corners(*cmd.points)
    assert screen.inflate(0.01).contains_rect(box)


def test_label_avoids_target_and_edges():
    screen = Rect(0, 0, 1920, 1080)
    target = Rect(800, 1040, 100, 30)  # bottom edge: label must go above
    cmd = label("Click Save", near=target, screen=screen)
    box = Rect.from_corners(*cmd.points)
    assert box.y2 <= target.y and not box.intersects(target)
    wide = place_box(
        (300, 40), Rect(10, 10, 5, 5), screen, avoid=[Rect(0, 0, 1920, 60)]
    )
    assert not wide.intersects(Rect(0, 0, 1920, 60))
    # Nowhere free: least overlap is returned and still on screen.
    tiny = Rect(0, 0, 100, 100)
    forced = place_box((90, 90), Rect(0, 0, 100, 100), tiny)
    assert tiny.contains_rect(forced)


def test_measure_text_wraps_and_breaks_long_words():
    box = measure_text("hello world " * 10, font_px=16, max_width=120)
    assert len(box.lines) > 3 and box.width <= 120
    long = measure_text("x" * 100, font_px=16, max_width=50)
    assert all(len(line) >= 1 for line in long.lines) and long.width <= 50
    assert measure_text("").lines == ("",)
    assert measure_text("漢字").width == 32
    assert node_size("A") == (72.0, 40.0)
    assert node_size("x" * 80)[0] == 220.0


def test_circle_encloses_target_corners():
    target = Rect(500, 400, 200, 60)
    cmd = circle(target, screen=Rect(0, 0, 1920, 1080))
    x1, y1, x2, y2 = cmd.points
    cx, cy, a, b = (x1 + x2) / 2, (y1 + y2) / 2, (x2 - x1) / 2, (y2 - y1) / 2
    for px, py in [(500, 400), (700, 400), (500, 460), (700, 460)]:
        assert ((px - cx) / a) ** 2 + ((py - cy) / b) ** 2 <= 1.0


def test_arrow_to_uses_monitor_of_target():
    desk = VirtualDesktop(
        (
            Monitor(Rect(0, 0, 1920, 1080), primary=True),
            Monitor(Rect(1920, 0, 1280, 1024)),
        )
    )
    cmd = arrow_to({"x": 1930, "y": 500, "w": 40, "h": 40}, screen=desk)
    sx, sy, tx, ty = cmd.points
    assert 1920 <= sx <= 3200 and 1920 <= tx  # stays on monitor 2

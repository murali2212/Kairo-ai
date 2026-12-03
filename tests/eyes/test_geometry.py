# ruff: noqa: E501
"""Virtual-desktop geometry."""

from __future__ import annotations

import math

import pytest

from kairo.eyes.geometry import (
    GeometryError,
    Monitor,
    Point,
    Rect,
    VirtualDesktop,
    bounding_rect,
    parse_point,
    parse_rect,
    parse_target,
)

DUAL = VirtualDesktop(
    (
        Monitor(Rect(0, 0, 1920, 1080), 1.0, True, "1"),
        Monitor(Rect(-1280, -200, 1280, 1024), 1.25, False, "2"),
    )
)


def test_rect_basics():
    r = Rect.from_corners(10, 40, 0, 20)
    assert (r.x, r.y, r.w, r.h) == (0, 20, 10, 20)
    assert r.corners() == [0, 20, 10, 40]
    assert r.center == Point(5, 30)
    assert r.inflate(5) == Rect(-5, 15, 20, 30)
    assert r.inflate(-100).w == 0
    assert r.translate(1, 2) == Rect(1, 22, 10, 20)
    assert r.contains(Point(10, 40)) and not r.contains(Point(10, 40), strict=True)


def test_rect_set_operations():
    a, b = Rect(0, 0, 10, 10), Rect(5, 5, 10, 10)
    assert a.intersects(b)
    assert a.intersection(b) == Rect(5, 5, 5, 5)
    assert a.union(b) == Rect(0, 0, 15, 15)
    assert not a.intersects(Rect(10, 0, 5, 5))  # touching edges only
    assert a.intersection(Rect(20, 20, 1, 1)) is None
    assert Rect(0, 0, 100, 100).contains_rect(a)


def test_fit_moves_and_shrinks():
    screen = Rect(0, 0, 100, 100)
    assert screen.fit(Rect(90, 95, 20, 20)) == Rect(80, 80, 20, 20)
    assert screen.fit(Rect(-50, 10, 300, 20)) == Rect(0, 10, 100, 20)


@pytest.mark.parametrize(
    "bad", [(0, 0, -1, 5), (math.nan, 0, 1, 1), (0, math.inf, 1, 1)]
)
def test_rect_rejects_bad_values(bad):
    with pytest.raises(GeometryError):
        Rect(*bad)


def test_desktop_bounds_and_lookup():
    assert DUAL.bounds == Rect(-1280, -200, 3200, 1280)
    assert DUAL.primary.name == "1"
    assert DUAL.monitor_at(Point(-10, 0)).name == "2"
    # A point in the gap below monitor 2 snaps to the nearest monitor.
    assert DUAL.monitor_at(Point(-600, 1000)).name == "2"
    assert DUAL.clamp_point(Point(-600, 1000)) == Point(-600, 824)
    assert DUAL.monitor_for(Rect(-100, 0, 1000, 50)).name == "1"
    assert DUAL.to_dict()["monitors"][1]["scale"] == 1.25
    with pytest.raises(GeometryError):
        VirtualDesktop(())


def test_primary_falls_back_to_first():
    desk = VirtualDesktop((Monitor(Rect(0, 0, 10, 10), name="a"),))
    assert desk.primary.name == "a"
    assert VirtualDesktop.single(800, 600).bounds == Rect(0, 0, 800, 600)


def test_parsers():
    assert parse_point([1, 2]) == Point(1, 2)
    assert parse_point({"x": 1, "y": 2.5}) == Point(1, 2.5)
    assert parse_rect({"x": 1, "y": 2, "w": 3, "h": 4}) == Rect(1, 2, 3, 4)
    assert parse_rect({"x": 1, "y": 2, "width": 3, "height": 4}) == Rect(1, 2, 3, 4)
    assert parse_rect({"x1": 5, "y1": 5, "x2": 1, "y2": 1}) == Rect(1, 1, 4, 4)
    assert parse_rect({"left": 0, "top": 0, "right": 2, "bottom": 3}) == Rect(
        0, 0, 2, 3
    )
    assert parse_rect([0, 0, 10, 20]) == Rect(0, 0, 10, 20)
    assert parse_target([3, 4]) == Rect(3, 4, 0, 0)
    assert parse_target({"x": 3, "y": 4}) == Rect(3, 4, 0, 0)
    assert parse_target(Point(1, 1)) == Rect(1, 1, 0, 0)
    assert bounding_rect([Point(3, 1), Point(0, 5)]) == Rect(0, 1, 3, 4)


@pytest.mark.parametrize(
    "bad",
    [
        "0,0",
        [1],
        [1, 2, 3],
        {"x": 1},
        {"x": True, "y": 1},
        {"x": 0, "y": 0, "w": -1, "h": 1},
        {"foo": 1},
        object(),
    ],
)
def test_parsers_reject_garbage(bad):
    with pytest.raises(GeometryError):
        parse_rect(bad) if not isinstance(bad, list) or len(bad) != 1 else parse_point(
            bad
        )


def test_parse_point_rejects():
    with pytest.raises(GeometryError):
        parse_point("1,2")
    with pytest.raises(GeometryError):
        parse_point([1, 2, 3])
    with pytest.raises(GeometryError):
        bounding_rect([])

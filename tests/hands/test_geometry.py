"""Pure snap geometry and monitor selection."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.hands.api import Monitor, Rect
from kairo.hands.geometry import (
    POSITIONS,
    TILES,
    describe_monitor,
    describe_position,
    frame_to_window_rect,
    monitor_for_rect,
    normalize_position,
    parse_rect,
    select_monitor,
    snap_rect,
    tile_rect,
)

LAPTOP = Monitor(
    0,
    1,
    "Built-in Display",
    Rect(0, 0, 1920, 1200),
    Rect(0, 0, 1920, 1152),
    internal=True,
    primary=True,
)
EXTERNAL = Monitor(
    1, 2, "DELL U2720Q", Rect(1920, 0, 2560, 1440), Rect(1920, 0, 2560, 1392)
)
MONS = [LAPTOP, EXTERNAL]


@pytest.mark.parametrize(
    ("spoken", "canonical"),
    [
        ("left", "left"),
        ("Left half", "left"),
        ("right side of the screen", "right"),
        ("upper right", "top-right"),
        ("Bottom Left", "bottom-left"),
        ("middle third", "center-third"),
        ("left two thirds", "left-two-thirds"),
        ("left-third", "left-third"),
        ("maximize", "full"),
        ("full screen", "full"),
        ("centre", "center"),
        ("top_half", "top"),
    ],
)
def test_normalize_position(spoken: str, canonical: str) -> None:
    assert normalize_position(spoken) == canonical


@pytest.mark.parametrize("bad", ["", "diagonal", "left-fifth", "???"])
def test_normalize_position_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        normalize_position(bad)


def test_halves_on_external_work_area() -> None:
    work = EXTERNAL.work
    assert tile_rect("left", work) == Rect(1920, 0, 1280, 1392)
    assert tile_rect("right", work) == Rect(3200, 0, 1280, 1392)
    assert tile_rect("full", work) == work
    assert tile_rect("top-right", work) == Rect(3200, 0, 1280, 696)


def test_thirds_odd_width_have_no_gaps() -> None:
    work = Rect(10, 5, 1001, 700)
    a, b, c = (
        tile_rect(p, work) for p in ("left-third", "center-third", "right-third")
    )
    assert a.x == 10 and a.right == b.x and b.right == c.x and c.right == work.right
    assert tile_rect("left-two-thirds", work).right == b.right


def test_center_keeps_size_or_defaults() -> None:
    work = Rect(0, 0, 1000, 800)
    assert snap_rect("center", work, Rect(0, 0, 400, 300)) == Rect(300, 250, 400, 300)
    assert snap_rect("center", work, None) == Rect(200, 120, 600, 560)
    assert snap_rect("center", work, Rect(0, 0, 2000, 900)) == Rect(200, 120, 600, 560)
    # wider than the work area only in one dimension: capped
    assert snap_rect("center", work, Rect(0, 0, 1200, 400)) == Rect(0, 200, 1000, 400)


def test_describe_position() -> None:
    assert describe_position("left") == "left half"
    assert describe_position("center-third") == "middle third"
    assert describe_position("weird") == "weird"


@given(
    x=st.integers(-5000, 5000),
    y=st.integers(-5000, 5000),
    w=st.integers(3, 8000),
    h=st.integers(3, 8000),
)
def test_tiles_partition_work_area(x: int, y: int, w: int, h: int) -> None:
    work = Rect(x, y, w, h)
    for group in (
        ("left", "right"),
        ("top", "bottom"),
        ("left-third", "center-third", "right-third"),
        ("top-left", "top-right", "bottom-left", "bottom-right"),
    ):
        rects = [tile_rect(p, work) for p in group]
        assert sum(r.area for r in rects) == work.area
        for i, a in enumerate(rects):
            assert work.intersection(a) == a.area  # inside
            for b in rects[i + 1 :]:
                assert a.intersection(b) == 0


@given(
    w=st.integers(1, 5000),
    h=st.integers(1, 5000),
    cw=st.integers(1, 9000),
    ch=st.integers(1, 9000),
)
def test_center_always_fits(w: int, h: int, cw: int, ch: int) -> None:
    work = Rect(100, 50, w, h)
    r = snap_rect("center", work, Rect(0, 0, cw, ch))
    assert work.intersection(r) == r.area and r.width >= 1 and r.height >= 1


@given(st.sampled_from(POSITIONS))
def test_every_position_round_trips(pos: str) -> None:
    assert normalize_position(pos) == pos
    assert normalize_position(pos.replace("-", " ").upper()) == pos


def test_parse_rect_forms() -> None:
    assert parse_rect([1, 2, 3, 4]) == Rect(1, 2, 3, 4)
    assert parse_rect("10, 20, 300x400") == Rect(10, 20, 300, 400)
    assert parse_rect({"x": 1, "y": 2, "w": 3, "h": 4}) == Rect(1, 2, 3, 4)
    work = EXTERNAL.work
    assert parse_rect([10, 10, 100, 100], work) == Rect(1930, 10, 100, 100)
    assert parse_rect([0.0, 0.0, 0.5, 1.0], work) == Rect(1920, 0, 1280, 1392)
    assert parse_rect("0.5,0,0.5,0.5", work) == Rect(3200, 0, 1280, 696)


@pytest.mark.parametrize(
    "bad",
    [[1, 2, 3], "a,b,c,d", {"x": 1}, [0, 0, -5, 5], 42, [0, 0, float("nan"), 1]],
)
def test_parse_rect_rejects(bad: object) -> None:
    with pytest.raises(ValueError):
        parse_rect(bad)


@given(st.text(max_size=40))
def test_parse_rect_never_crashes_on_text(text: str) -> None:
    try:
        r = parse_rect(text)
    except ValueError:
        return
    assert r.width > 0 and r.height > 0


def test_frame_to_window_rect_adds_invisible_borders() -> None:
    window = Rect(93, 100, 816, 639)  # GetWindowRect
    frame = Rect(100, 100, 802, 632)  # 7 px left/right/bottom borders
    target = Rect(0, 0, 960, 1040)
    out = frame_to_window_rect(target, window, frame)
    assert out == Rect(-7, 0, 974, 1047)


@given(st.integers(0, 12), st.integers(0, 12), st.integers(0, 12), st.integers(0, 12))
def test_frame_correction_is_exact(dl: int, dt: int, dr: int, db: int) -> None:
    frame = Rect(500, 400, 300, 200)
    window = Rect(500 - dl, 400 - dt, 300 + dl + dr, 200 + dt + db)
    target = Rect(10, 20, 640, 480)
    out = frame_to_window_rect(target, window, frame)
    # applying the same borders to the output yields the target frame
    assert Rect(out.x + dl, out.y + dt, out.width - dl - dr, out.height - dt - db) == (
        target
    )


def test_monitor_for_rect() -> None:
    assert monitor_for_rect(MONS, Rect(2000, 100, 500, 500)) is EXTERNAL
    assert monitor_for_rect(MONS, Rect(1800, 0, 400, 300)) is EXTERNAL  # most area
    assert monitor_for_rect(MONS, Rect(-900, 0, 100, 100)) is LAPTOP  # off-screen
    with pytest.raises(ValueError):
        monitor_for_rect([], Rect(0, 0, 1, 1))


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        (None, LAPTOP),
        ("", LAPTOP),
        ("laptop", LAPTOP),
        ("internal", LAPTOP),
        ("Laptop screen", LAPTOP),
        ("external", EXTERNAL),
        ("External monitor", EXTERNAL),
        ("primary", LAPTOP),
        ("1", LAPTOP),
        (2, EXTERNAL),
        ("monitor 2", EXTERNAL),
        ("second", EXTERNAL),
        ("other", EXTERNAL),
        ("right", EXTERNAL),
        ("left", LAPTOP),
        ("dell", EXTERNAL),
    ],
)
def test_select_monitor(spec: object, expected: Monitor) -> None:
    assert select_monitor(MONS, spec) is expected


def test_select_monitor_current_and_errors() -> None:
    assert select_monitor(MONS, "current", EXTERNAL) is EXTERNAL
    assert select_monitor(MONS, "other", EXTERNAL) is LAPTOP
    with pytest.raises(LookupError, match="no screen 3"):
        select_monitor(MONS, "3")
    with pytest.raises(LookupError):
        select_monitor(MONS, "projector")
    with pytest.raises(LookupError):
        select_monitor([], "laptop")
    solo = [EXTERNAL]
    with pytest.raises(LookupError, match="laptop"):
        select_monitor(solo, "laptop")
    with pytest.raises(LookupError, match="only one"):
        select_monitor(solo, "other", EXTERNAL)


def test_select_external_on_desktop_pc_means_secondary() -> None:
    a = Monitor(0, 1, "A", Rect(0, 0, 100, 100), Rect(0, 0, 100, 90), primary=True)
    b = Monitor(1, 2, "B", Rect(100, 0, 100, 100), Rect(100, 0, 100, 90))
    assert select_monitor([a, b], "external") is b
    assert select_monitor([a], "external") is a
    assert describe_monitor(b, [a, b]) == "screen 2"


def test_describe_monitor() -> None:
    assert describe_monitor(LAPTOP, MONS) == "the laptop screen"
    assert describe_monitor(EXTERNAL, MONS) == "the external monitor"
    assert describe_monitor(LAPTOP, [LAPTOP]) == "the screen"


def test_tiles_cover_all_named_positions() -> None:
    assert set(POSITIONS) == set(TILES) | {"center"}

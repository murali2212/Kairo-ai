# ruff: noqa: E501
"""DrawCommand validation and normalisation."""

from __future__ import annotations

import math

import pytest

from kairo.assistant.contracts import DrawCommand, DrawKind
from kairo.eyes.draw.validate import (
    MAX_COMMANDS_PER_FRAME,
    DrawError,
    clean_text,
    command_from_wire,
    command_to_wire,
    normalize_color,
    normalize_command,
    normalize_frame,
)
from kairo.eyes.geometry import Monitor, Rect, VirtualDesktop

DESK = VirtualDesktop.single(1920, 1080)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("#ABC", "#aabbcc"),
        ("#abcd", "#aabbccdd"),
        ("#11223344", "#11223344"),
        ("#112233ff", "#112233"),
        (" Red ", "#ef4444"),
        ("kairo", "#7c5cff"),
    ],
)
def test_normalize_color(raw, want):
    assert normalize_color(raw) == want


@pytest.mark.parametrize(
    "bad", ["", "rgb(1,2,3)", "#12", "#12345", "chartreuse", 3, None]
)
def test_normalize_color_rejects(bad):
    with pytest.raises(DrawError):
        normalize_color(bad)


def test_clean_text():
    assert clean_text("  a\n\tb\x00c  ") == "a bc"
    assert clean_text(None) == ""
    out = clean_text("x" * 200, 10)
    assert out == "x" * 9 + "…" and len(out) == 10
    with pytest.raises(DrawError):
        clean_text(5)


def _cmd(**kw):
    base = {"kind": "box", "points": [10, 10, 50, 50]}
    base.update(kw)
    return base


def test_normalize_clamps_and_fills_defaults():
    cmd = normalize_command(
        _cmd(points=[-100, 1000, 30, 2000], width=99, ttl_ms=-5, label="hi\n"), DESK
    )
    assert cmd.points == [0, 1000, 30, 1080]
    assert cmd.width == 24 and cmd.ttl_ms == 0 and cmd.label == "hi"
    assert cmd.color == "#7c5cff" and cmd.id.startswith("draw_")
    assert cmd.kind is DrawKind.BOX


def test_arrow_points_clamp_to_nearest_monitor():
    desk = VirtualDesktop(
        (
            Monitor(Rect(0, 0, 1000, 1000), primary=True),
            Monitor(Rect(1000, 0, 1000, 500)),
        )
    )
    cmd = normalize_command({"kind": "arrow", "points": [1500, 900, 5000, -40]}, desk)
    # (1500, 900) lies in the gap below monitor 2 -> snapped onto it.
    assert cmd.points == [1500, 500, 2000, 0]


def test_cards_are_moved_fully_on_screen():
    data = {"index": 1, "total": 2, "text": "Do it"}
    cmd = normalize_command(
        {"kind": "step", "points": [1800, 1000, 2120, 1200], "data": data}, DESK
    )
    assert cmd.points == [1600, 880, 1920, 1080]


def test_degenerate_rect_gets_a_minimum_size():
    cmd = normalize_command(_cmd(points=[5000, 5000, 5000, 5000]), DESK)
    r = Rect.from_corners(*cmd.points)
    assert r.w >= 1 and r.h >= 1 and DESK.bounds.contains_rect(r)


def test_text_point_and_path():
    t = normalize_command({"kind": "text", "points": [3000, 5], "label": "x"}, DESK)
    assert t.points == [1920, 5]
    p = normalize_command({"kind": "path", "points": [0, 0, 10, 10, 20, 0]}, DESK)
    assert p.points == [0, 0, 10, 10, 20, 0]


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "zigzag", "points": []},
        {"kind": "arrow", "points": [1, 2, 3]},
        {"kind": "box", "points": [1, 2]},
        {"kind": "text", "points": [1, 2, 3]},
        {"kind": "path", "points": [1, 2]},
        {"kind": "path", "points": [1, 2, 3, 4, 5]},
        {"kind": "path", "points": [0.0] * 2002},
        {"kind": "box", "points": [0, 0, math.nan, 4]},
        {"kind": "box", "points": [0, 0, "1", 4]},
        {"kind": "box", "points": [0, 0, 1, 1], "width": math.inf},
        {"kind": "box", "points": [0, 0, 1, 1], "id": "bad id!"},
        {"kind": "box", "points": [0, 0, 1, 1], "color": "nope"},
        {"kind": "box", "points": "0,0,1,1"},
        {"kind": "box", "points": [0, 0, 1, 1], "data": [1]},
        {"kind": "box", "points": [0, 0, 1, 1], "extra": 1},
        {"points": [0, 0, 1, 1]},
        {
            "kind": "step",
            "points": [0, 0, 9, 9],
            "data": {"index": 0, "total": 2, "text": "a"},
        },
        {
            "kind": "step",
            "points": [0, 0, 9, 9],
            "data": {"index": 3, "total": 2, "text": "a"},
        },
        {
            "kind": "step",
            "points": [0, 0, 9, 9],
            "data": {"index": 1, "total": 1, "text": " "},
        },
        {
            "kind": "step",
            "points": [0, 0, 9, 9],
            "data": {"index": "1", "total": 1, "text": "a"},
        },
        {"kind": "clear", "data": {"ids": ["ok", "not ok"]}},
        {"kind": "clear", "data": {"ids": "x"}},
    ],
)
def test_normalize_rejects(bad):
    with pytest.raises(DrawError):
        normalize_command(bad, DESK)


def test_normalize_rejects_non_command():
    with pytest.raises(DrawError):
        normalize_command(42, DESK)  # type: ignore[arg-type]


def test_clear_and_step_data():
    clear = normalize_command({"kind": "clear", "data": {"ids": ["a", "b"]}}, DESK)
    assert clear.points == [] and clear.data == {"ids": ["a", "b"]}
    assert normalize_command({"kind": "clear"}, DESK).data == {}
    step = normalize_command(
        {
            "kind": "step",
            "points": [0, 0, 300, 200],
            "data": {"index": 2, "total": 3, "text": " Next  one ", "x": 1},
        },
        DESK,
    )
    assert step.data == {"index": 2, "total": 3, "text": "Next one"}


def test_frame_limits_and_duplicates():
    many = [_cmd(id=f"c{i}") for i in range(MAX_COMMANDS_PER_FRAME + 1)]
    with pytest.raises(DrawError, match="at most"):
        normalize_frame(many, DESK)
    with pytest.raises(DrawError, match="duplicate"):
        normalize_frame([_cmd(id="a"), _cmd(id="a")], DESK)
    assert len(normalize_frame(many[:3], DESK)) == 3


def test_wire_roundtrip_matches_protocol_keys():
    cmd = DrawCommand(kind=DrawKind.ARROW, points=[1, 2, 3, 4], label="x", id="a1")
    wire = command_to_wire(cmd)
    assert set(wire) == {
        "id",
        "kind",
        "points",
        "label",
        "color",
        "width",
        "ttl_ms",
        "data",
    }
    assert wire["kind"] == "arrow"
    back = command_from_wire(wire)
    assert back.points == [1, 2, 3, 4] and back.id == "a1"

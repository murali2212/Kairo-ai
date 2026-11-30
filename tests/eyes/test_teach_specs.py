# ruff: noqa: E501
"""Teach-me sequences, explain frames and high-level specs."""

from __future__ import annotations

import pytest

from kairo.eyes.draw.specs import build_command, build_commands
from kairo.eyes.draw.teach import TeachStep, explain, session_of, step_card_size, steps
from kairo.eyes.draw.validate import DrawError
from kairo.eyes.geometry import Rect

SCREEN = Rect(0, 0, 1920, 1080)


def test_steps_frames_have_highlight_arrow_and_card():
    seq = steps(
        [
            {"target": [100, 100, 200, 140], "text": "Open Settings", "title": "Start"},
            {"target": {"x": 1800, "y": 1000}, "text": "Click the clock"},
        ],
        screen=SCREEN,
        session_id="teach_abc",
    )
    assert seq.total == 2
    f1 = seq.frame(0)
    assert [c.kind.value for c in f1] == ["highlight", "arrow", "step"]
    assert [c.id for c in f1] == ["teach_abc:1:hl", "teach_abc:1:arrow", "teach_abc:1"]
    card = f1[-1]
    assert card.data == {"index": 1, "total": 2, "text": "Open Settings"}
    assert card.label == "Start"
    card_rect = Rect.from_corners(*card.points)
    target = Rect(100, 100, 100, 40)
    assert SCREEN.contains_rect(card_rect) and not card_rect.intersects(target)
    sx, sy, tx, ty = f1[1].points
    assert card_rect.contains(type(target.center)(sx, sy))  # arrow leaves the card
    f2 = seq.frame(1)
    assert f2[-1].data["index"] == 2
    assert SCREEN.contains_rect(Rect.from_corners(*f2[-1].points))
    with pytest.raises(IndexError):
        seq.frame(2)
    assert session_of("teach_abc:2:hl") == "teach_abc"


def test_step_card_size_grows_with_text():
    short = step_card_size("Click")
    long = step_card_size("Click " * 40, "A title")
    assert short[0] == long[0] == 320 and long[1] > short[1]


@pytest.mark.parametrize(
    "bad", [[], [5], [{"target": [0, 0, 1, 1], "text": " "}], [{"text": "x"}]]
)
def test_steps_reject(bad):
    with pytest.raises((DrawError, ValueError)):
        steps(bad, screen=SCREEN)


def test_steps_accepts_teachstep():
    seq = steps([TeachStep(Rect(5, 5, 10, 10), "x")], screen=SCREEN)
    assert seq.frame(0)[-1].data["total"] == 1


def test_explain_frames_accumulate():
    frames = explain(
        [
            {
                "say": "This is the CPU",
                "draw": [{"type": "box", "target": [0, 0, 50, 50]}],
            },
            {
                "say": "and the RAM",
                "draw": [{"type": "circle", "target": [100, 100, 150, 150]}],
                "hold_ms": 99999,
            },
        ],
        screen=SCREEN,
    )
    assert [f.replace for f in frames] == [True, False]
    assert frames[0].hold_ms == 1500 and frames[1].hold_ms == 60000
    assert frames[1].commands[0].kind.value == "circle"
    with pytest.raises(DrawError):
        explain([], screen=SCREEN)
    with pytest.raises(DrawError):
        explain([5], screen=SCREEN)
    with pytest.raises(DrawError):
        explain([{"hold_ms": "x"}], screen=SCREEN)


def test_spec_arrow_with_label_avoids_target():
    cmds = build_command(
        {
            "type": "arrow",
            "target": [500, 500, 600, 540],
            "label": "Here",
            "color": "red",
            "ttl_ms": 5000,
        },
        screen=SCREEN,
    )
    assert [c.kind.value for c in cmds] == ["arrow", "text"]
    assert cmds[0].color == "#ef4444" and cmds[1].ttl_ms == 5000
    assert not Rect.from_corners(*cmds[1].points).intersects(Rect(500, 500, 100, 40))


@pytest.mark.parametrize("kind", ["circle", "box", "highlight"])
def test_spec_shapes(kind):
    cmds = build_command(
        {"type": kind, "target": [10, 10, 60, 60], "label": "x"}, screen=SCREEN
    )
    assert cmds[0].kind.value == kind and cmds[1].kind.value == "text"


def test_spec_misc_types():
    out = build_commands(
        [
            {"type": "label", "text": "Hello", "near": [300, 300]},
            {"type": "path", "points": [[0, 0], [10, 10]]},
            {
                "type": "chart",
                "chart": "line",
                "labels": ["a", "b"],
                "series": [{"name": "s", "values": [1, 2]}],
                "at": [100, 100, 600, 400],
            },
            {"type": "diagram", "nodes": ["a", "b"], "edges": [["a", "b"]]},
            {"type": "clear", "ids": ["x1"]},
            {"kind": "box", "points": [0, 0, 5, 5], "id": "raw1"},
        ],
        screen=SCREEN,
    )
    assert [c.kind.value for c in out] == [
        "text",
        "path",
        "chart",
        "diagram",
        "clear",
        "box",
    ]
    assert out[2].points == [100, 100, 600, 400]
    assert out[4].data == {"ids": ["x1"]}
    assert out[5].id == "raw1"


@pytest.mark.parametrize(
    "bad",
    [
        5,
        {"type": "laser"},
        {"type": "arrow"},
        {"type": "arrow", "target": "the button"},
        {"type": "steps", "steps": []},
        {"type": "label", "text": "", "near": [1, 1]},
        {"type": "path", "points": [[0, 0, 0]]},
    ],
)
def test_spec_rejects(bad):
    with pytest.raises(DrawError):
        build_command(bad, screen=SCREEN)


def test_build_commands_needs_list():
    with pytest.raises(DrawError):
        build_commands({"type": "box"}, screen=SCREEN)  # type: ignore[arg-type]

"""The Python drawing toolkit and the C# overlay must agree on the wire format.

desktop/overlay/KairoOverlay.cs reads:
- points[0..3] (two corners) for arrow, circle, box, highlight, text, step, chart
  and diagram, and a flat point list for path;
- data.{index,total,text} for step;
- data.{type,title,labels,series[].{name,values}} for chart;
- data.{nodes[].{id,label,x,y}, edges[].{from,to,label}} for diagram.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kairo.eyes.draw import build_commands, command_to_wire, steps

SOURCE = (
    Path(__file__).resolve().parents[2] / "desktop" / "overlay" / "KairoOverlay.cs"
).read_text(encoding="utf-8")

TARGET = {"x": 500, "y": 300, "w": 100, "h": 60}
SPECS = [
    {"type": "arrow", "target": TARGET, "label": "here"},
    {"type": "circle", "target": TARGET},
    {"type": "box", "target": TARGET},
    {"type": "highlight", "target": TARGET},
    {"type": "text", "text": "Hello", "near": TARGET},
    {
        "type": "chart",
        "chart": "bar",
        "title": "T",
        "labels": ["a", "b"],
        "series": [{"name": "s", "values": [1, 2]}],
        "at": {"x": 100, "y": 100, "w": 400, "h": 300},
    },
    {
        "type": "diagram",
        "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        "edges": [{"from": "a", "to": "b", "label": "go"}],
        "at": {"x": 100, "y": 400, "w": 600, "h": 300},
    },
]


def _wire(spec: dict) -> dict:
    (cmd,) = [
        c
        for c in build_commands([spec])
        if c.kind.value != "text" or spec["type"] == "text"
    ][:1]
    return command_to_wire(cmd)


@pytest.mark.parametrize("spec", SPECS, ids=[s["type"] for s in SPECS])
def test_every_kind_has_two_corner_points_and_is_json_safe(spec) -> None:  # type: ignore[no-untyped-def]
    wire = _wire(spec)
    json.dumps(wire)  # the overlay parses this JSON
    assert len(wire["points"]) >= 4 and all(
        isinstance(v, (int, float)) for v in wire["points"]
    )
    assert f'case "{wire["kind"]}"' in SOURCE  # the overlay knows how to paint it


def test_chart_and_diagram_data_match_what_the_overlay_reads() -> None:
    chart = _wire(SPECS[5])["data"]
    assert {"type", "title", "labels", "series"} <= set(chart)
    assert {"name", "values"} <= set(chart["series"][0])
    diagram = _wire(SPECS[6])["data"]
    assert {"id", "label", "x", "y"} <= set(diagram["nodes"][0])
    assert {"from", "to"} <= set(diagram["edges"][0])


def test_step_frames_carry_index_total_and_text() -> None:
    seq = steps(
        [
            {"target": TARGET, "text": "Open Settings"},
            {"target": {"x": 700, "y": 500, "w": 80, "h": 30}, "text": "Click it"},
        ]
    )
    frame = [command_to_wire(c) for c in seq.frame(1)]
    step = next(w for w in frame if w["kind"] == "step")
    assert step["data"] == {"index": 2, "total": 2, "text": "Click it"}
    assert 'case "step"' in SOURCE


def test_every_draw_kind_the_contract_allows_is_painted_or_a_clear() -> None:
    from kairo.assistant.contracts import DrawKind

    for kind in DrawKind:
        assert kind is DrawKind.CLEAR or f'case "{kind.value}"' in SOURCE, kind


def test_overlay_reads_the_events_the_server_sends() -> None:
    assert '"ui.draw"' in SOURCE and '"guardian.panic"' in SOURCE
    assert '"client\\":\\"overlay\\"' in SOURCE  # authenticates as an overlay client

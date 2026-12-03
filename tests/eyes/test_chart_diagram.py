# ruff: noqa: E501
"""Chart validation and diagram layout invariants."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kairo.eyes.draw.chart import validate_chart_data
from kairo.eyes.draw.diagram import (
    count_crossings,
    layout_diagram,
    validate_diagram_data,
)
from kairo.eyes.draw.layout import node_size
from kairo.eyes.draw.toolkit import chart, diagram
from kairo.eyes.draw.validate import DrawError
from kairo.eyes.geometry import Rect

SCREEN = Rect(0, 0, 1920, 1080)


def test_chart_normalises():
    out = validate_chart_data(
        {
            "type": "bar",
            "title": " Sales\n",
            "labels": ["Q1", 2, "Q3"],
            "series": [{"name": "", "values": [1, 2.5, -3]}],
        }
    )
    assert out == {
        "type": "bar",
        "title": "Sales",
        "labels": ["Q1", "2", "Q3"],
        "series": [{"name": "Series 1", "values": [1.0, 2.5, -3.0]}],
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "donut", "labels": ["a"], "series": [{"values": [1]}]},
        {"type": "bar", "labels": "abc", "series": [{"values": [1]}]},
        {"type": "bar", "labels": [], "series": [{"values": []}]},
        {"type": "bar", "labels": ["a"] * 51, "series": [{"values": [1] * 51}]},
        {"type": "bar", "labels": ["a"], "series": "x"},
        {"type": "bar", "labels": ["a"], "series": []},
        {"type": "bar", "labels": ["a"], "series": [{"values": [1]}] * 9},
        {"type": "bar", "labels": ["a"], "series": [5]},
        {"type": "bar", "labels": ["a"], "series": [{"values": 1}]},
        {"type": "bar", "labels": ["a", "b"], "series": [{"values": [1]}]},
        {"type": "bar", "labels": ["a"], "series": [{"values": ["1"]}]},
        {"type": "bar", "labels": ["a"], "series": [{"values": [True]}]},
        {"type": "line", "labels": ["a"], "series": [{"values": [float("nan")]}]},
        {"type": "bar", "labels": [{"x": 1}], "series": [{"values": [1]}]},
        {"type": "pie", "labels": ["a"], "series": [{"values": [1]}, {"values": [2]}]},
        {"type": "pie", "labels": ["a", "b"], "series": [{"values": [1, -1]}]},
        {"type": "pie", "labels": ["a"], "series": [{"values": [0]}]},
    ],
)
def test_chart_rejects(bad):
    with pytest.raises(DrawError):
        validate_chart_data(bad)


def test_chart_builder_accepts_bare_values_and_default_card():
    cmd = chart("pie", ["a", "b"], [3, 1], "Split", screen=SCREEN)
    assert cmd.data["series"] == [{"name": "Split", "values": [3.0, 1.0]}]
    card = Rect.from_corners(*cmd.points)
    assert SCREEN.contains_rect(card) and card.w == 520


def _assert_layout_ok(nodes, edges, rect, direction="LR"):
    lay = layout_diagram(nodes, edges, rect, direction=direction)
    ids = {n["id"] if isinstance(n, dict) else n for n in nodes}
    assert set(lay.positions) == ids
    if lay.fits:
        for nid, (x, y) in lay.positions.items():
            w, h = node_size(next(n["label"] for n in nodes if n["id"] == nid))
            assert rect.x <= x - w / 2 and x + w / 2 <= rect.x2 + 1e-6
            assert rect.y <= y - h / 2 and y + h / 2 <= rect.y2 + 1e-6
        for layer in lay.layers:
            boxes = []
            for nid in layer:
                x, y = lay.positions[nid]
                w, h = node_size(next(n["label"] for n in nodes if n["id"] == nid))
                boxes.append(Rect(x - w / 2, y - h / 2, w, h))
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    assert not boxes[i].intersects(boxes[j])
    return lay


def test_layered_layout_of_a_dag():
    nodes = [{"id": c, "label": c} for c in "ABCDE"]
    edges = [
        {"from": "A", "to": "B"},
        {"from": "B", "to": "C"},
        {"from": "A", "to": "D"},
        {"from": "D", "to": "E"},
        {"from": "C", "to": "E"},
    ]
    lay = _assert_layout_ok(nodes, edges, Rect(0, 0, 900, 400))
    layer_of = {n: i for i, layer in enumerate(lay.layers) for n in layer}
    assert layer_of == {"A": 0, "B": 1, "D": 1, "C": 2, "E": 3}
    for e in edges:  # every edge points rightwards in LR
        assert lay.positions[e["from"]][0] < lay.positions[e["to"]][0]
    tb = _assert_layout_ok(nodes, edges, Rect(0, 0, 600, 700), "TB")
    for e in edges:
        assert tb.positions[e["from"]][1] < tb.positions[e["to"]][1]


def test_barycenter_removes_crossings():
    nodes = [{"id": i, "label": i} for i in ["a", "b", "x", "y"]]
    # Input order puts x above y although b->x and a->y: one crossing.
    edges = [{"from": "a", "to": "y"}, {"from": "b", "to": "x"}]
    pairs = [(e["from"], e["to"]) for e in edges]
    assert count_crossings([["a", "b"], ["x", "y"]], pairs) == 1
    lay = layout_diagram(nodes, edges, Rect(0, 0, 600, 300))
    assert count_crossings(lay.layers, pairs) == 0


def test_cycles_and_self_loops_are_handled():
    nodes = [{"id": c, "label": c} for c in "ABC"]
    edges = [
        {"from": "A", "to": "B"},
        {"from": "B", "to": "C"},
        {"from": "C", "to": "A"},
        {"from": "B", "to": "B"},
    ]
    lay = _assert_layout_ok(nodes, edges, Rect(0, 0, 800, 300))
    assert len(lay.layers) == 3


def test_layout_squeezes_when_too_small():
    nodes = [{"id": str(i), "label": "node " + str(i)} for i in range(10)]
    edges = [{"from": str(i), "to": str(i + 1)} for i in range(9)]
    lay = layout_diagram(nodes, edges, Rect(0, 0, 300, 100))
    assert not lay.fits
    for x, y in lay.positions.values():
        assert 0 <= x <= 300 and 0 <= y <= 100


@settings(max_examples=120, deadline=None)
@given(
    st.integers(1, 12).flatmap(
        lambda n: st.tuples(
            st.just(n),
            st.lists(
                st.tuples(st.integers(0, n - 1), st.integers(0, n - 1)), max_size=20
            ),
        )
    )
)
def test_layout_invariants_random_graphs(case):
    n, raw_edges = case
    nodes = [{"id": f"n{i}", "label": f"N{i}"} for i in range(n)]
    edges = [{"from": f"n{a}", "to": f"n{b}"} for a, b in raw_edges]
    lay = _assert_layout_ok(nodes, edges, Rect(0, 0, 1800, 1000))
    layer_of = {nid: i for i, layer in enumerate(lay.layers) for nid in layer}
    # Edges between different layers always go from a lower to a higher layer,
    # except edges reversed to break cycles (at most the number of edges).
    forward = sum(1 for a, b in raw_edges if layer_of[f"n{a}"] < layer_of[f"n{b}"])
    same = sum(1 for a, b in raw_edges if layer_of[f"n{a}"] == layer_of[f"n{b}"])
    assert same == sum(1 for a, b in raw_edges if a == b)
    assert forward + same <= len(raw_edges)


def test_validate_diagram_data():
    out = validate_diagram_data(
        {
            "nodes": ["A", {"id": "B", "label": "Bee"}],
            "edges": [["A", "B"]],
            "title": "T",
        },
        Rect(0, 0, 500, 300),
    )
    assert [n["id"] for n in out["nodes"]] == ["A", "B"]
    assert out["edges"] == [{"from": "A", "to": "B", "label": ""}]
    assert out["title"] == "T"
    placed = validate_diagram_data(
        {"nodes": [{"id": "A", "x": -50, "y": 9999}]}, Rect(0, 0, 500, 300)
    )
    assert placed["nodes"][0]["x"] == 36 and placed["nodes"][0]["y"] == 280
    raw = validate_diagram_data({"nodes": [{"id": "A", "x": 1, "y": 2}]}, None)
    assert raw["nodes"][0]["x"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"nodes": "A"},
        {"nodes": []},
        {"nodes": [{"id": str(i)} for i in range(41)]},
        {"nodes": [5]},
        {"nodes": [{"id": ""}]},
        {"nodes": ["A", "A"]},
        {"nodes": [{"id": "A", "x": "1", "y": 2}]},
        {"nodes": [{"id": "A", "x": float("inf"), "y": 2}]},
        {"nodes": ["A"], "edges": "A->B"},
        {"nodes": ["A"], "edges": [["A", "Z"]]},
        {"nodes": ["A"], "edges": [5]},
        {"nodes": ["A"], "edges": [["A", "A"]] * 121},
        {"nodes": ["A"], "direction": "RL"},
    ],
)
def test_validate_diagram_rejects(bad):
    with pytest.raises(DrawError):
        validate_diagram_data(bad, Rect(0, 0, 500, 300))


def test_diagram_needs_rect_without_positions():
    with pytest.raises(DrawError):
        validate_diagram_data({"nodes": ["A"]}, None)


def test_diagram_builder():
    cmd = diagram(
        ["Mic", "STT", "Brain"],
        [["Mic", "STT"], ["STT", "Brain"]],
        title="Pipeline",
        screen=SCREEN,
    )
    card = Rect.from_corners(*cmd.points)
    assert SCREEN.contains_rect(card)
    xs = [n["x"] for n in cmd.data["nodes"]]
    assert xs == sorted(xs)
    assert cmd.data["title"] == "Pipeline"

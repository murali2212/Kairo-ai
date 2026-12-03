"""Diagram validation and a layered (Sugiyama-style) auto-layout.

Layout steps: break cycles (DFS back edges are reversed for layering only),
assign layers by longest path, order nodes inside each layer with barycenter
sweeps to reduce edge crossings, then spread layers and nodes evenly inside
the target rectangle. Node boxes use :func:`kairo.eyes.draw.layout.node_size`,
the same formula as the overlay renderer.

Wire form: ``{"nodes": [{"id","label","x","y"}], "edges": [{"from","to","label"}]}``
with ``x``/``y`` the node centre in virtual-desktop pixels.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Sequence

from kairo.eyes.draw.layout import node_size
from kairo.eyes.geometry import Rect

__all__ = [
    "MAX_EDGES",
    "MAX_NODES",
    "DiagramLayout",
    "count_crossings",
    "layout_diagram",
    "validate_diagram_data",
]

MAX_NODES = 40
MAX_EDGES = 120
_LABEL = 40
TITLE_SPACE = 34.0
PAD = 20.0


def _err(msg: str) -> ValueError:
    from kairo.eyes.draw.validate import DrawError

    return DrawError(msg)


def _clean(value: Any, limit: int) -> str:
    from kairo.eyes.draw.validate import clean_text

    return clean_text(value if isinstance(value, str) else str(value or ""), limit)


def _parse(nodes: Any, edges: Any) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if not isinstance(nodes, Sequence) or isinstance(nodes, (str, bytes)):
        raise _err("diagram nodes must be a list")
    if not 1 <= len(nodes) <= MAX_NODES:
        raise _err(f"diagram needs 1-{MAX_NODES} nodes")
    out_nodes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for n in nodes:
        if isinstance(n, str):
            n = {"id": n, "label": n}
        if not isinstance(n, Mapping):
            raise _err("each node must be an object with an id")
        nid = n.get("id")
        if not isinstance(nid, str) or not nid.strip():
            raise _err("node id must be a non-empty string")
        if nid in seen:
            raise _err(f"duplicate node id {nid!r}")
        seen.add(nid)
        node: dict[str, Any] = {"id": nid, "label": _clean(n.get("label", nid), _LABEL)}
        node["label"] = node["label"] or nid[:_LABEL]
        if "x" in n or "y" in n:
            for key in ("x", "y"):
                v = n.get(key)
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise _err(f"node {nid!r} {key} must be a number")
                if v != v or v in (float("inf"), float("-inf")):
                    raise _err(f"node {nid!r} {key} must be finite")
                node[key] = float(v)
        out_nodes.append(node)
    edges = edges or []
    if not isinstance(edges, Sequence) or isinstance(edges, (str, bytes)):
        raise _err("diagram edges must be a list")
    if len(edges) > MAX_EDGES:
        raise _err(f"diagram has more than {MAX_EDGES} edges")
    out_edges = []
    for e in edges:
        if isinstance(e, Sequence) and not isinstance(e, (str, bytes)) and len(e) == 2:
            e = {"from": e[0], "to": e[1]}
        if not isinstance(e, Mapping):
            raise _err("each edge must be an object with from and to")
        src, dst = e.get("from"), e.get("to")
        if src not in seen or dst not in seen:
            raise _err(f"edge {src!r} -> {dst!r} references an unknown node")
        out_edges.append(
            {"from": src, "to": dst, "label": _clean(e.get("label", ""), _LABEL)}
        )
    return out_nodes, out_edges


@dataclass(frozen=True, slots=True)
class DiagramLayout:
    layers: tuple[tuple[str, ...], ...]  # node ids per layer, in drawing order
    positions: dict[str, tuple[float, float]]  # node centre
    fits: bool  # False when the rect was too small and nodes were squeezed


def _break_cycles(
    ids: list[str], edges: list[tuple[str, str]]
) -> list[tuple[str, str]]:
    adj: dict[str, list[str]] = defaultdict(list)
    for s, t in edges:
        adj[s].append(t)
    state: dict[str, int] = {}
    back: set[tuple[str, str]] = set()
    for root in ids:
        if root in state:
            continue
        stack = [(root, iter(adj[root]))]
        state[root] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[node] = 2
                stack.pop()
            elif state.get(nxt) == 1:
                back.add((node, nxt))
            elif nxt not in state:
                state[nxt] = 1
                stack.append((nxt, iter(adj[nxt])))
    return [(t, s) if (s, t) in back else (s, t) for s, t in edges if s != t]


def _assign_layers(ids: list[str], dag: list[tuple[str, str]]) -> dict[str, int]:
    preds: dict[str, list[str]] = defaultdict(list)
    succs: dict[str, list[str]] = defaultdict(list)
    indeg = {i: 0 for i in ids}
    for s, t in dag:
        preds[t].append(s)
        succs[s].append(t)
        indeg[t] += 1
    order = [i for i in ids if indeg[i] == 0]
    layer = {i: 0 for i in ids}
    k = 0
    while k < len(order):
        node = order[k]
        k += 1
        for t in succs[node]:
            layer[t] = max(layer[t], layer[node] + 1)
            indeg[t] -= 1
            if indeg[t] == 0:
                order.append(t)
    return layer


def count_crossings(
    layers: Sequence[Sequence[str]], edges: Sequence[tuple[str, str]]
) -> int:
    """Edge crossings between adjacent layers (edges spanning layers are skipped)."""
    pos = {n: (li, i) for li, layer in enumerate(layers) for i, n in enumerate(layer)}
    total = 0
    for li in range(len(layers) - 1):
        segs = []
        for s, t in edges:
            (ls, ps), (lt, pt) = pos[s], pos[t]
            if ls == li and lt == li + 1:
                segs.append((ps, pt))
            elif lt == li and ls == li + 1:
                segs.append((pt, ps))
        for a in range(len(segs)):
            for b in range(a + 1, len(segs)):
                (a1, a2), (b1, b2) = segs[a], segs[b]
                if (a1 - b1) * (a2 - b2) < 0:
                    total += 1
    return total


def _order_layers(
    ids: list[str], dag: list[tuple[str, str]], layer: dict[str, int], sweeps: int
) -> list[list[str]]:
    n_layers = max(layer.values()) + 1
    layers: list[list[str]] = [[] for _ in range(n_layers)]
    for i in ids:
        layers[layer[i]].append(i)
    preds: dict[str, list[str]] = defaultdict(list)
    succs: dict[str, list[str]] = defaultdict(list)
    for s, t in dag:
        preds[t].append(s)
        succs[s].append(t)

    def reorder(target: list[str], ref: list[str], nbrs: dict[str, list[str]]) -> None:
        pos = {n: i for i, n in enumerate(ref)}
        here = {n: i for i, n in enumerate(target)}

        def bary(n: str) -> float:
            ps = [pos[m] for m in nbrs[n] if m in pos]
            return sum(ps) / len(ps) if ps else float(here[n])

        target.sort(key=lambda n: (bary(n), here[n]))

    best = [list(lr) for lr in layers]
    best_cross = count_crossings(best, dag)
    for _ in range(sweeps):
        for li in range(1, n_layers):
            reorder(layers[li], layers[li - 1], preds)
        for li in range(n_layers - 2, -1, -1):
            reorder(layers[li], layers[li + 1], succs)
        cross = count_crossings(layers, dag)
        if cross < best_cross:
            best, best_cross = [list(lr) for lr in layers], cross
    return best


def layout_diagram(
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, str]],
    rect: Rect,
    *,
    direction: Literal["LR", "TB"] = "LR",
    title: bool = False,
    sweeps: int = 4,
) -> DiagramLayout:
    """Compute node centres inside ``rect`` (minus padding and title space)."""
    ids = [str(n["id"]) for n in nodes]
    labels = {str(n["id"]): str(n.get("label", n["id"])) for n in nodes}
    dag = _break_cycles(ids, [(e["from"], e["to"]) for e in edges])
    layer = _assign_layers(ids, dag)
    layers = _order_layers(ids, dag, layer, sweeps)
    sizes = {i: node_size(labels[i]) for i in ids}

    top = rect.y + PAD + (TITLE_SPACE if title else 0.0)
    inner = Rect(
        rect.x + PAD, top, max(rect.w - 2 * PAD, 1), max(rect.y2 - PAD - top, 1)
    )
    horizontal = direction == "LR"
    # Main axis: one band per layer; cross axis: nodes within a layer.
    main_len = inner.w if horizontal else inner.h
    cross_len = inner.h if horizontal else inner.w
    band = [max(sizes[n][0 if horizontal else 1] for n in lr) for lr in layers]
    main_gap_total = main_len - sum(band)
    fits = main_gap_total >= 0
    main_gap = main_gap_total / len(layers) if fits else 0.0
    squeeze_main = 1.0 if fits else main_len / sum(band)

    positions: dict[str, tuple[float, float]] = {}
    cursor = (inner.x if horizontal else inner.y) + main_gap / 2
    for li, lr in enumerate(layers):
        width = band[li] * squeeze_main
        main_c = cursor + width / 2
        cursor += width + main_gap
        extents = [sizes[n][1 if horizontal else 0] for n in lr]
        free = cross_len - sum(extents)
        if free < 0:
            fits = False
        gap = max(free, 0.0) / len(lr)
        squeeze = 1.0 if free >= 0 else cross_len / sum(extents)
        c2 = (inner.y if horizontal else inner.x) + gap / 2
        for n, ext in zip(lr, extents):
            ext *= squeeze
            cross_c = c2 + ext / 2
            c2 += ext + gap
            x, y = (main_c, cross_c) if horizontal else (cross_c, main_c)
            positions[n] = (round(x, 2), round(y, 2))
    return DiagramLayout(tuple(tuple(lr) for lr in layers), positions, fits)


def validate_diagram_data(
    data: Mapping[str, Any], rect: Rect | None = None
) -> dict[str, Any]:
    """Validate nodes/edges; lay out nodes that have no ``x``/``y`` inside ``rect``.

    Positioned nodes are clamped into ``rect`` so their boxes stay visible.
    """
    nodes, edges = _parse(data.get("nodes"), data.get("edges"))
    title = _clean(data.get("title", ""), 80)
    direction = data.get("direction", "LR")
    if direction not in ("LR", "TB"):
        raise _err("diagram direction must be 'LR' or 'TB'")
    if any("x" not in n for n in nodes):
        if rect is None:
            raise _err("diagram without node positions needs a target rect")
        lay = layout_diagram(nodes, edges, rect, direction=direction, title=bool(title))
        for n in nodes:
            n["x"], n["y"] = lay.positions[n["id"]]
    elif rect is not None:
        for n in nodes:
            w, h = node_size(n["label"])
            hw, hh = min(w / 2, rect.w / 2), min(h / 2, rect.h / 2)
            n["x"] = min(max(n["x"], rect.x + hw), rect.x2 - hw)
            n["y"] = min(max(n["y"], rect.y + hh), rect.y2 - hh)
    out: dict[str, Any] = {
        "nodes": [
            {"id": n["id"], "label": n["label"], "x": n["x"], "y": n["y"]}
            for n in nodes
        ],
        "edges": edges,
    }
    if title:
        out["title"] = title
    return out

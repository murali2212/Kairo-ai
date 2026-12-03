"""Turn high-level drawing specs (what an LLM writes) into DrawCommands.

A spec is a dict with ``type``; a dict with ``kind`` is a raw DrawCommand.

=============  ===============================================================
type           fields
=============  ===============================================================
arrow          ``target`` (rect or point), ``from``?, ``label``?
circle         ``target``, ``label``?
box            ``target``, ``label``?
highlight      ``target``
label / text   ``text``, ``near`` (rect or point)
path           ``points``: ``[[x, y], ...]``
chart          ``chart`` (bar/line/pie), ``labels``, ``series``, ``title``?, ``at``?
diagram        ``nodes``, ``edges``, ``title``?, ``at``?, ``direction``?
clear          ``ids``?
=============  ===============================================================

Common optional fields: ``color``, ``ttl_ms``, ``width``, ``id``.
``steps`` and ``explain`` specs are sequences and are handled by the overlay
provider (see :mod:`kairo.eyes.providers`).
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from kairo.assistant.contracts import DrawCommand, DrawKind
from kairo.eyes.draw import toolkit as tk
from kairo.eyes.draw.validate import DEFAULT_COLOR, DrawError, normalize_command
from kairo.eyes.geometry import GeometryError, Rect, parse_target

__all__ = ["SEQUENCE_TYPES", "SPEC_TYPES", "build_command", "build_commands"]

SPEC_TYPES = (
    "arrow",
    "circle",
    "box",
    "highlight",
    "label",
    "text",
    "path",
    "chart",
    "diagram",
    "clear",
)
SEQUENCE_TYPES = ("steps", "explain")


def _common(spec: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("color", "ttl_ms", "id"):
        if spec.get(key) is not None:
            out[key] = spec[key]
    return out


def _target(spec: Mapping[str, Any], key: str = "target") -> Rect:
    if spec.get(key) is None:
        raise DrawError(f"'{spec.get('type')}' needs '{key}'")
    try:
        return parse_target(spec[key])
    except GeometryError as exc:
        raise DrawError(f"bad {key}: {exc}") from exc


def build_command(
    spec: Mapping[str, Any], *, screen: tk.Screen = None
) -> list[DrawCommand]:
    """One spec -> one or more commands (an arrow with a label gives two)."""
    if not isinstance(spec, Mapping):
        raise DrawError("each drawing must be an object")
    if "kind" in spec:
        return [normalize_command(spec, tk.desktop_for(screen))]
    kind = spec.get("type")
    if kind in SEQUENCE_TYPES:
        raise DrawError(f"'{kind}' must be the only item of an overlay.draw call")
    if kind not in SPEC_TYPES:
        raise DrawError(f"unknown drawing type {kind!r}")
    common = _common(spec)
    text = spec.get("label") or ""
    try:
        if kind == "arrow":
            target = _target(spec)
            arrow = tk.arrow_to(
                target, from_point=spec.get("from"), screen=screen, **common
            )
            out = [arrow]
            if text:
                start = Rect(arrow.points[0], arrow.points[1], 0, 0)
                out.append(
                    tk.label(
                        text,
                        near=start,
                        screen=screen,
                        avoid=[target],
                        color=common.get("color", DEFAULT_COLOR),
                        ttl_ms=common.get("ttl_ms", 0),
                    )
                )
            return out
        if kind in ("circle", "box", "highlight"):
            target = _target(spec)
            builder = {"circle": tk.circle, "box": tk.box, "highlight": tk.highlight}[
                kind
            ]
            shape = builder(target, screen=screen, **common)
            out = [shape]
            if text:
                out.append(
                    tk.label(
                        text,
                        near=Rect.from_corners(*shape.points),
                        screen=screen,
                        color=common.get("color", DEFAULT_COLOR),
                        ttl_ms=common.get("ttl_ms", 0),
                    )
                )
            return out
        if kind in ("label", "text"):
            near = _target(spec, "near")
            return [
                tk.label(spec.get("text") or text, near=near, screen=screen, **common)
            ]
        if kind == "path":
            return [tk.path(spec.get("points") or [], screen=screen, **common)]
        if kind == "chart":
            return [
                tk.chart(
                    spec.get("chart") or spec.get("chart_type"),
                    spec.get("labels") or [],
                    spec.get("series") or [],
                    spec.get("title") or "",
                    at=spec.get("at"),
                    screen=screen,
                    **common,
                )
            ]
        if kind == "diagram":
            return [
                tk.diagram(
                    spec.get("nodes") or [],
                    spec.get("edges") or [],
                    title=spec.get("title") or "",
                    at=spec.get("at"),
                    direction=spec.get("direction", "LR"),
                    screen=screen,
                    **common,
                )
            ]
        ids = spec.get("ids") or []
        return [
            normalize_command(
                DrawCommand(kind=DrawKind.CLEAR, data={"ids": ids} if ids else {}),
                tk.desktop_for(screen),
            )
        ]
    except GeometryError as exc:
        raise DrawError(str(exc)) from exc


def build_commands(
    specs: Iterable[Mapping[str, Any]], *, screen: tk.Screen = None
) -> list[DrawCommand]:
    if isinstance(specs, Mapping) or not isinstance(specs, Iterable):
        raise DrawError("drawings must be a list")
    out: list[DrawCommand] = []
    for spec in specs:
        out.extend(build_command(spec, screen=screen))
    return out

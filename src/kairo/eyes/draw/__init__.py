"""Overlay drawing toolkit: validated :class:`DrawCommand` builders."""

from kairo.eyes.draw.chart import validate_chart_data
from kairo.eyes.draw.diagram import layout_diagram, validate_diagram_data
from kairo.eyes.draw.layout import measure_text, place_arrow, place_box
from kairo.eyes.draw.specs import build_command, build_commands
from kairo.eyes.draw.teach import ExplainFrame, StepSequence, TeachStep, explain, steps
from kairo.eyes.draw.toolkit import (
    arrow_to,
    box,
    chart,
    circle,
    diagram,
    highlight,
    label,
    path,
)
from kairo.eyes.draw.validate import (
    DrawError,
    command_from_wire,
    command_to_wire,
    normalize_color,
    normalize_command,
    normalize_frame,
)

__all__ = [
    "DrawError",
    "ExplainFrame",
    "StepSequence",
    "TeachStep",
    "arrow_to",
    "box",
    "build_command",
    "build_commands",
    "chart",
    "circle",
    "command_from_wire",
    "command_to_wire",
    "diagram",
    "explain",
    "highlight",
    "label",
    "layout_diagram",
    "measure_text",
    "normalize_color",
    "normalize_command",
    "normalize_frame",
    "path",
    "place_arrow",
    "place_box",
    "steps",
    "validate_chart_data",
    "validate_diagram_data",
]

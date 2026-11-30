"""Teach-me step sequences and explain-and-draw frame sequences.

A teach-me session shows one step at a time: a highlight on the target, a
step card (numbered callout with Back/Next) placed beside it, and an arrow
from the card to the target. Ids follow ``<session>:<n>`` for the card and
``<session>:<n>:hl`` / ``<session>:<n>:arrow`` for the rest, so an
``overlay.done`` for any of them identifies the session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from kairo.assistant.contracts import DrawCommand, DrawKind, new_id
from kairo.eyes.draw.layout import measure_text, place_box
from kairo.eyes.draw.toolkit import (
    Screen,
    _finish,
    arrow_to,
    highlight,
    screen_rect,
)
from kairo.eyes.draw.validate import (
    DEFAULT_COLOR,
    MAX_STEP_TEXT_CHARS,
    DrawError,
    clean_text,
)
from kairo.eyes.geometry import Rect, parse_target

__all__ = [
    "CARD_WIDTH",
    "ExplainFrame",
    "StepSequence",
    "TeachStep",
    "explain",
    "session_of",
    "step_card_size",
    "steps",
]

CARD_WIDTH = 320.0
CARD_FONT_PX = 15.0
MAX_STEPS = 50
MAX_FRAMES = 30
ARROW_ROOM = 96.0


def step_card_size(text: str, title: str = "") -> tuple[float, float]:
    """Card size; the overlay lays out header, text and a 32 px button row."""
    body = measure_text(text, font_px=CARD_FONT_PX, max_width=CARD_WIDTH - 32)
    header = 22.0 + (
        measure_text(title, font_px=15, max_width=CARD_WIDTH - 32).height
        if title
        else 0
    )
    return (CARD_WIDTH, 14 + header + body.height + 12 + 32 + 14)


def session_of(drawing_id: str) -> str:
    """Session id of a teach-me drawing id: ``"teach_x:2:hl"`` -> ``"teach_x"``."""
    return drawing_id.split(":", 1)[0]


@dataclass(frozen=True, slots=True)
class TeachStep:
    target: Rect
    text: str
    title: str = ""


class StepSequence:
    """Frames for a teach-me walkthrough; ``frame(i)`` is 0-based."""

    def __init__(
        self,
        items: Sequence[TeachStep],
        *,
        screen: Screen = None,
        color: str = DEFAULT_COLOR,
        session_id: str | None = None,
    ) -> None:
        if not 1 <= len(items) <= MAX_STEPS:
            raise DrawError(f"a walkthrough needs 1-{MAX_STEPS} steps")
        self.items = tuple(items)
        self.screen = screen
        self.color = color
        self.session_id = session_id or new_id("teach_")

    @property
    def total(self) -> int:
        return len(self.items)

    def frame(self, index: int) -> list[DrawCommand]:
        if not 0 <= index < self.total:
            raise IndexError(f"step {index} out of range 0..{self.total - 1}")
        step = self.items[index]
        n = index + 1
        sid = f"{self.session_id}:{n}"
        mon = screen_rect(self.screen, step.target)
        size = step_card_size(step.text, step.title)
        card = place_box(
            size,
            step.target,
            mon,
            gap=ARROW_ROOM,
            prefer=("right", "left", "below", "above"),
        )
        # The arrow leaves from the card edge closest to the target.
        start = card.clamp_point(step.target.center)
        cmds = [highlight(step.target, screen=self.screen, id=f"{sid}:hl")]
        if not card.intersects(step.target.inflate(10)):
            cmds.append(
                arrow_to(
                    step.target,
                    from_point=start,
                    screen=self.screen,
                    color=self.color,
                    id=f"{sid}:arrow",
                )
            )
        cmds.append(
            _finish(
                DrawKind.STEP,
                card.corners(),
                self.screen,
                label=step.title,
                color=self.color,
                data={"index": n, "total": self.total, "text": step.text},
                id=sid,
            )
        )
        return cmds


def steps(
    items: Sequence[Mapping[str, Any] | TeachStep],
    *,
    screen: Screen = None,
    color: str = DEFAULT_COLOR,
    session_id: str | None = None,
) -> StepSequence:
    """Build a walkthrough from ``[{"target": rect|point, "text": str, "title"?}]``."""
    parsed = []
    for item in items:
        if isinstance(item, TeachStep):
            parsed.append(item)
            continue
        if not isinstance(item, Mapping):
            raise DrawError("each step must be an object with target and text")
        text = clean_text(item.get("text", ""), MAX_STEP_TEXT_CHARS)
        if not text:
            raise DrawError("each step needs text")
        parsed.append(
            TeachStep(
                parse_target(item.get("target")),
                text,
                clean_text(item.get("title", ""), 60),
            )
        )
    return StepSequence(parsed, screen=screen, color=color, session_id=session_id)


@dataclass(slots=True)
class ExplainFrame:
    """One beat of an explain-and-draw sequence: what to add and what to say."""

    commands: list[DrawCommand]
    say: str = ""
    hold_ms: int = 1500
    replace: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def explain(
    frames: Sequence[Mapping[str, Any]],
    *,
    screen: Screen = None,
    default_hold_ms: int = 1500,
) -> list[ExplainFrame]:
    """Build explain-and-draw frames from ``[{"say", "draw": [spec...], "hold_ms"}]``.

    Drawings accumulate: the first frame replaces whatever was on screen, later
    frames add to it.
    """
    from kairo.eyes.draw.specs import build_commands

    if not 1 <= len(frames) <= MAX_FRAMES:
        raise DrawError(f"explain needs 1-{MAX_FRAMES} frames")
    out = []
    for i, fr in enumerate(frames):
        if not isinstance(fr, Mapping):
            raise DrawError("each explain frame must be an object")
        hold = fr.get("hold_ms", default_hold_ms)
        if isinstance(hold, bool) or not isinstance(hold, (int, float)):
            raise DrawError("hold_ms must be a number")
        out.append(
            ExplainFrame(
                build_commands(fr.get("draw", []), screen=screen),
                clean_text(fr.get("say", ""), 400),
                int(min(max(hold, 0), 60_000)),
                replace=(i == 0),
            )
        )
    return out

"""Varied short lines, chosen to fit the moment and never twice in a row.

Only moments where the line is true when spoken are listed: nothing here
claims that something finished or failed.
"""

from __future__ import annotations

import random
import re

PHRASES: dict[str, tuple[str, ...]] = {
    "wake": (
        "Yes?",
        "Yeah, tell me.",
        "I'm here.",
        "Go ahead.",
        "I'm listening.",
        "What's up?",
        "Hey, what do you need?",
        "I'm all ears.",
    ),
    "screen": (
        "Let me see.",
        "Taking a look.",
        "Okay, looking at your screen.",
        "Give me a sec, I'll look.",
    ),
    "search": (
        "Let me check.",
        "Looking it up.",
        "Let me look that up.",
        "Okay, searching.",
    ),
    "action": (
        "On it.",
        "Sure.",
        "Okay, one sec.",
        "Got it.",
        "Alright, working on it.",
        "Sure thing.",
        "Yeah, give me a moment.",
    ),
    "think": (
        "Hmm, let me think.",
        "Give me a second.",
        "One moment.",
        "Okay, let's see.",
        "Let me work that out.",
    ),
    "long_task": (
        "On it. I'll tell you when it's ready.",
        "Sure, this might take a bit.",
        "Okay, I'll work on that in the background.",
        "Got it. I'll let you know.",
    ),
}

_SEARCH = re.compile(r"\b(search|find|look up|google|check)\b", re.IGNORECASE)
_ACTION = re.compile(
    r"\b(open|close|play|send|make|create|move|type|go to|install|set|turn)\b",
    re.IGNORECASE,
)


def ack_category(text: str, model_role: str) -> str:
    """Which kind of "working on it" line fits this request."""
    if model_role == "vision":
        return "screen"
    if _SEARCH.search(text):
        return "search"
    if _ACTION.search(text):
        return "action"
    return "think"


class Phrases:
    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()
        self._last: dict[str, str] = {}

    def pick(self, category: str) -> str:
        options = PHRASES[category]
        line = self._rng.choice(
            [o for o in options if o != self._last.get(category)] or list(options)
        )
        self._last[category] = line
        return line


__all__ = ["PHRASES", "Phrases", "ack_category"]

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
        "Hey there.",
        "Yeah, what is it?",
        "Ready when you are.",
        "Go for it.",
        "What can I do?",
        "Haan, tell me.",
        "I'm with you, go on.",
        "What's the plan?",
        "Hit me.",
        "Yes, I can hear you.",
        "At your service, boss.",
        "How may I help, boss?",
        "Online and listening.",
        "For you, boss, anytime.",
        "Standing by.",
    ),
    "screen": (
        "Let me see.",
        "Taking a look.",
        "Okay, looking at your screen.",
        "Give me a sec, I'll look.",
        "Let me peek at that.",
        "One sec, reading your screen.",
        "Okay, what have we got here.",
        "Having a look now.",
        "Let me check what's open.",
        "Scanning your screen now.",
        "Visual analysis under way.",
        "Allow me to take a look, boss.",
    ),
    "search": (
        "Let me check.",
        "Looking it up.",
        "Let me look that up.",
        "Okay, searching.",
        "Let me dig into that.",
        "Hang on, finding it.",
        "Let me hunt that down.",
        "Checking that for you.",
        "One sec, I'll search.",
        "Running a search now.",
        "Pulling up what I can find.",
        "Allow me to look into it.",
    ),
    "action": (
        "On it.",
        "Sure.",
        "Okay, one sec.",
        "Got it.",
        "Alright, working on it.",
        "Sure thing.",
        "Yeah, give me a moment.",
        "Yep, doing that.",
        "Cool, give me a sec.",
        "Okay, here we go.",
        "Right, let's do it.",
        "Sure, just a moment.",
        "Alright, I've got this.",
        "No problem, one second.",
        "Okay, starting now.",
        "Fine by me, one sec.",
        "Let's get that going.",
        "Right away, boss.",
        "As you wish.",
        "Very good, boss.",
        "Consider it in hand.",
        "Initiating now.",
        "Certainly, boss.",
    ),
    "think": (
        "Hmm, let me think.",
        "Give me a second.",
        "One moment.",
        "Okay, let's see.",
        "Let me work that out.",
        "Okay, thinking.",
        "Let me figure that out.",
        "Hmm, good one.",
        "Right, give me a moment.",
        "Let me think that through.",
        "Ah, okay, one sec.",
        "So, let me see.",
        "Interesting, hold on.",
        "Processing, one moment.",
        "Running the numbers.",
        "Allow me a moment, boss.",
        "Analysing that now.",
    ),
    "long_task": (
        "On it. I'll tell you when it's ready.",
        "Sure, this might take a bit.",
        "Okay, I'll work on that in the background.",
        "Got it. I'll let you know.",
        "This one needs a little time. I'll update you.",
        "Leave it with me, I'll report back.",
        "I'll get started and let you know.",
        "Okay, carry on, I'll tell you when I'm done.",
        "I'll handle it in the background, boss.",
        "This may take a while. I'll keep you posted.",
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

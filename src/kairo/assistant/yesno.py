"""Interpret a spoken or typed reply to a confirmation prompt as yes / no / unclear.

Matching is phrase-based with longest-match-first scanning, so "don't do it" is
a *no* even though it contains "do it", and "no problem" is a *yes*. A reply
that contains both polarities, or neither, is :attr:`Answer.UNCLEAR` and the
caller re-asks.
"""

from __future__ import annotations

import re
from enum import Enum


class Answer(str, Enum):
    YES = "yes"
    NO = "no"
    UNCLEAR = "unclear"


_YES = [
    "yes",
    "yeah",
    "yea",
    "yep",
    "yup",
    "sure",
    "ok",
    "okay",
    "alright",
    "all right",
    "do it",
    "go ahead",
    "go for it",
    "confirm",
    "confirmed",
    "approve",
    "approved",
    "affirmative",
    "please do",
    "of course",
    "absolutely",
    "definitely",
    "sounds good",
    "proceed",
    "correct",
    "send it",
    "yes please",
    "no problem",
    "no worries",
    "why not",
]
_NO = [
    "no",
    "nope",
    "nah",
    "not",
    "dont",
    "dont do it",
    "do not",
    "do not do it",
    "cancel",
    "cancel it",
    "stop",
    "wait",
    "hold on",
    "abort",
    "deny",
    "denied",
    "negative",
    "never mind",
    "nevermind",
    "not now",
    "no thanks",
    "no thank you",
    "of course not",
    "absolutely not",
    "definitely not",
    "forget it",
    "skip it",
]

_PHRASES: dict[tuple[str, ...], Answer] = {}
for _p in _YES:
    _PHRASES[tuple(_p.split())] = Answer.YES
for _p in _NO:
    _PHRASES[tuple(_p.split())] = Answer.NO
_MAX_LEN = max(len(k) for k in _PHRASES)
_FILLERS = frozenset({"kairo", "um", "uh", "hmm", "just", "then"})
_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    lowered = text.lower().replace("’", "'").replace("'", "")
    return [t for t in _TOKEN.findall(lowered) if t not in _FILLERS]


def interpret(text: str) -> Answer:
    """Classify a confirmation reply."""
    tokens = _tokens(text)
    seen: set[Answer] = set()
    i = 0
    while i < len(tokens):
        for length in range(min(_MAX_LEN, len(tokens) - i), 0, -1):
            hit = _PHRASES.get(tuple(tokens[i : i + length]))
            if hit is not None:
                seen.add(hit)
                i += length
                break
        else:
            i += 1
    if seen == {Answer.YES}:
        return Answer.YES
    if seen == {Answer.NO}:
        return Answer.NO
    return Answer.UNCLEAR


__all__ = ["Answer", "interpret"]

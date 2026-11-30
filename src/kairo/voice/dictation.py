"""Dictation clean-up: remove fillers and stutters, fix casing/punctuation."""

from __future__ import annotations

import re

FILLER_WORDS = ("um", "umm", "uh", "uhh", "uh-huh", "er", "erm", "ah", "hmm", "mm")
_FILLER = re.compile(
    r",?\s*(?<![\w'-])(?:"
    + "|".join(re.escape(f) for f in FILLER_WORDS)
    + r")(?![\w'-])[,.]?",
    re.IGNORECASE,
)
_PHRASES = re.compile(r"(?<!\w)(?:you know|i mean),?\s+(?=\w)", re.IGNORECASE)
_REPEAT = re.compile(r"\b(\w+)(?:\s+\1\b)+", re.IGNORECASE)
_NEWLINE = re.compile(r"\s*\bnew (line|paragraph)\b\s*", re.IGNORECASE)


def clean_dictation(text: str) -> str:
    """ "um so I I think we should, uh, ship it" -> "So I think we should ship it."."""
    t = _FILLER.sub(" ", text)
    t = _PHRASES.sub("", t)
    t = _REPEAT.sub(r"\1", t)
    t = _NEWLINE.sub(lambda m: "\n\n" if m.group(1).lower() == "paragraph" else "\n", t)
    lines = []
    for line in t.split("\n"):
        s = re.sub(r"[ \t]+", " ", line).strip()
        s = re.sub(r"\s+([,.;:!?])", r"\1", s)
        s = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", s)
        s = re.sub(r"^[,;:.\s]+", "", s)
        s = re.sub(r"[,;:]+$", "", s).strip()
        if s:
            s = s[0].upper() + s[1:]
            if s[-1] not in ".!?":
                s += "."
        lines.append(s)
    return "\n".join(lines).strip()


__all__ = ["FILLER_WORDS", "clean_dictation"]

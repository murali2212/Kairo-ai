"""User-taught named shortcuts: "when I say focus mode, close slack and open notion"."""

from __future__ import annotations

import re

from kairo.reflex.text import has_deixis

_TEACH = re.compile(
    r"^(?:from now on\s+(?:,\s+)?)?when(?:ever)?\s+i\s+(?:say|tell you)\s+(?P<rest>.+)$"
)
_BODY_LEAD = re.compile(r"^(?:then|you should|i want you to|do this|do|please)\s+")
_FORGET = re.compile(
    r"^(?:forget|delete|remove|unlearn|drop|erase)\s+(?:the\s+|my\s+)?"
    r"(?:shortcut\s+|command\s+|reflex\s+|routine\s+)?(?:called\s+|named\s+)?"
    r"(?P<name>.+?)(?:\s+(?:shortcut|command|reflex|routine))?$"
)
_TRIGGER_LEAD = re.compile(
    r"^(?:do|run|start|activate|enable|turn on|begin|trigger|go into|enter|"
    r"switch to|go to|launch)\s+(?:the\s+|my\s+)?"
)
_TRIGGER_TAIL = re.compile(r"\s+(?:shortcut|routine)$")
MAX_NAME_WORDS = 6


def clean_name(name: str) -> str:
    name = name.strip(" ,'\"")
    return " ".join(name.split())


def parse_teach(segmented: str) -> list[tuple[str, str]] | None:
    """Candidate (name, body) splits of "when I say NAME, BODY", best first.

    ``segmented`` is normalised text with commas kept. A comma after the name
    decides the split; otherwise every short name is offered (shortest first)
    and the caller keeps the first whose body the grammar fully understands.
    Returns None when the utterance is not a teaching request.
    """
    m = _TEACH.match(segmented)
    if not m:
        return None
    rest = m.group("rest")
    if " , " in rest:
        name, body = rest.split(" , ", 1)
        name = clean_name(name)
        body = _BODY_LEAD.sub("", body.strip())
        return [(name, body)] if _valid_name(name) and body else []
    toks = rest.split()
    out = []
    for k in range(1, min(MAX_NAME_WORDS, len(toks) - 1) + 1):
        name = clean_name(" ".join(toks[:k]))
        body = _BODY_LEAD.sub("", " ".join(toks[k:]))
        if _valid_name(name) and body:
            out.append((name, body))
    return out


def _valid_name(name: str) -> bool:
    words = name.split()
    return 0 < len(words) <= MAX_NAME_WORDS and not has_deixis(name)


def parse_forget(text: str) -> str | None:
    m = _FORGET.match(text)
    return clean_name(m.group("name")) if m else None


def trigger_names(text: str) -> list[str]:
    """Names this utterance could be calling ("start focus mode" -> "focus mode")."""
    names = [text]
    stripped = _TRIGGER_TAIL.sub("", _TRIGGER_LEAD.sub("", text))
    if stripped != text and stripped:
        names.append(stripped)
    return names


__all__ = [
    "MAX_NAME_WORDS",
    "clean_name",
    "parse_forget",
    "parse_teach",
    "trigger_names",
]

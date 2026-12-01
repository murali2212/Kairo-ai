"""Turn LLM markdown into text that sounds right when spoken."""

from __future__ import annotations

import re

CODE_PLACEHOLDER = "I've put the code on screen."

_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_INLINE_CODE = re.compile(r"`([^`]*)`")
_URL = re.compile(
    r"\b(?:https?://|www\.)([^\s/?#)\]]*[^\s/?#)\].,;:!?])"
    r"(?:[/?#][^\s)\]]*[^\s)\].,;:!?]|[/?#])?",
    re.IGNORECASE,
)
_HEADER = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)
_QUOTE = re.compile(r"^\s{0,3}>\s?", re.MULTILINE)
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s+", re.MULTILINE)
_EMPHASIS = re.compile(r"(?<!\w)[*_~]{1,3}(?=\S)|(?<=\S)[*_~]{1,3}(?!\w)")
_HTML = re.compile(r"</?[a-zA-Z][^>]*>")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}.*$", re.MULTILINE)
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?])")
_WS = re.compile(r"\s+")
_WORD = re.compile(r"[A-Za-z0-9]")


def _url_domain(m: re.Match[str]) -> str:
    host = m.group(1).rstrip(".,;:!?")
    return host[4:] if host.lower().startswith("www.") else host


def clean_for_speech(text: str) -> str:
    """Strip markdown and make links, URLs and lists speakable."""
    t = _IMAGE.sub(r"\1", text)
    t = _LINK.sub(r"\1", t)
    t = _INLINE_CODE.sub(r"\1", t)
    t = t.replace("```", " ")
    t = _URL.sub(_url_domain, t)
    t = _TABLE_RULE.sub("", t)
    t = _HEADER.sub("", t)
    t = _QUOTE.sub("", t)
    t = _BULLET.sub("", t)
    t = _HTML.sub("", t)
    t = t.replace("|", ", ")
    t = _EMPHASIS.sub("", t)
    t = _WS.sub(" ", t).strip()
    t = _SPACE_BEFORE_PUNCT.sub(r"\1", t)
    t = re.sub(r"^[,;:\s]+", "", t)
    return re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", t)


def count_words(text: str) -> int:
    return sum(1 for tok in text.split() if _WORD.search(tok))


__all__ = ["CODE_PLACEHOLDER", "clean_for_speech", "count_words"]

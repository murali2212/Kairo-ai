"""Transcript normalisation for the Reflex grammar.

Turns raw speech-to-text output into a canonical lowercase string: unicode
quotes and dashes folded, punctuation stripped (domain dots, decimals, URLs and
math symbols kept), wake words, politeness and fillers removed. Numbers in words
are converted lazily (``Utterance.num``) because app names such as "OneNote" must
keep their words.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from kairo.reflex.numbers import words_to_numbers

_FOLD = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‛": "'",
        "ʼ": "'",
        "`": "'",
        "´": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‐": "-",
        "‑": "-",
        "‒": "-",
        "–": "-",
        "—": " - ",
        "―": "-",
        "−": "-",
        "…": " ",
        " ": " ",
    }
)

_WAKE = r"(?:hey|hi|hello|ok|okay|yo)?\s*(?:kairo|cairo|kyro|kiro|kairoh|kai ro|kyra)"
_LEAD = re.compile(
    r"^(?:"
    rf"{_WAKE}|hey|hi|hello|ok|okay|yo|so|well|alright|all right|right|now|and|also|"
    r"then|oh|please|kindly|plz|pls|"
    r"(?:can|could|would|will) (?:you|u)(?: please| kindly)?|"
    r"would you mind|do you mind|"
    r"i (?:want|need|would like|'d like) you to|i'd like you to|"
    r"go ahead and|just|quickly|quick|do one thing|one sec|one second|"
    r"let's|lets|i want to|i wanna|i would like to|i'd like to"
    r")\s+"
)
_TRAIL = re.compile(
    r"\s+(?:please|plz|pls|for me|now|right now|thanks|thank you|"
    rf"{_WAKE}|yaar|yar|bro|buddy|dude|na|ok|okay|quickly|real quick|asap|"
    r"if you can|if possible|immediately)$"
)
_FILLER_TOKENS = frozenset(
    "um umm ummm uh uhh uhhh uhm er erm hmm hm mm please plz kindly quickly".split()
)
# "just" in the middle ("open just chrome") is filler, but keep it in "adjust".
_MID_PHRASES = re.compile(r"\b(?:you know|i mean|like i said|just)\b\s*")

DEICTIC = re.compile(r"\b(?:this|that|these|those|here|there|it|its|them)\b")

_URLISH = re.compile(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/[\w.\-/~%?=&#]*)?")

# Secrets: never echo or store anything that looks like an API key.
_KEY_RES = (
    re.compile(
        r"(?<![\w/])(?:sk-(?:ant-|proj-|or-)?|gsk_|xai-|AIza|hf_|ghp_|gho_|github_pat_|"
        r"pplx-|r8_|fw_|csk-|sk_live_|sk_test_|AKIA|nvapi-|tvly-)[A-Za-z0-9_\-]{12,}"
    ),
    re.compile(
        r"(?<![\w/.])(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])"
        r"[A-Za-z0-9_\-]{32,}(?![\w/])"
    ),
    re.compile(r"\b(?:s\s?k|ess kay)\s*(?:dash|hyphen)\s+\w+", re.I),
)


def looks_like_secret(raw: str) -> bool:
    """True when ``raw`` seems to contain an API key or token (said or pasted)."""
    return any(r.search(raw) for r in _KEY_RES)


def redact_secrets(raw: str) -> str:
    """``raw`` with every key-like token replaced by ``[secret]``."""
    for r in _KEY_RES:
        raw = r.sub(" [secret] ", raw)
    return raw


def _strip_punct(s: str) -> str:
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)  # 1,000 -> 1000
    s = s.replace("&", " and ")
    s = re.sub(r'["\[\]{}<>|\\~@#]', " ", s)
    s = re.sub(r"(?<![a-z0-9])'|'(?![a-z0-9])", " ", s)
    s = re.sub(r"[!?;]+", " ", s)
    s = re.sub(r",", " , ", s)
    s = re.sub(r":(?!//)(?!\d)|(?<!\d):(?!//)", " ", s)
    s = re.sub(r"\.{2,}", " ", s)
    s = re.sub(r"(?<![\w%)])\.|\.(?![\w(])", " ", s)  # keep 2.5, example.com
    return s


def _strip_edges(s: str) -> str:
    while True:
        new = _LEAD.sub("", s, count=1) if _LEAD.match(s) else s
        if new != s and new.strip(" ,"):
            s = new.strip(" ,")
            continue
        new = _TRAIL.sub("", s, count=1)
        if new != s and new.strip(" ,"):
            s = new.strip(" ,")
            continue
        return s


def normalize(raw: str, *, keep_commas: bool = False) -> str:
    """Canonical lowercase text of a transcript (see module docstring)."""
    s = unicodedata.normalize("NFKC", raw).translate(_FOLD).lower()
    s = _strip_punct(s)
    toks = [t for t in s.split() if t not in _FILLER_TOKENS]
    s = " ".join(toks)
    s = _MID_PHRASES.sub("", s)
    s = re.sub(r"\s+", " ", s).strip(" ,")
    s = re.sub(r"(?:\s*,)+", " ,", s)
    s = re.sub(r"^(?:-\s+)+|(?:\s+-)+$", "", s)
    s = _strip_edges(s)
    s = re.sub(r"^(?:-\s+)+|(?:\s+-)+$", "", s)
    if not keep_commas:
        s = " ".join(t for t in s.split() if t != ",")
    return s


@dataclass(slots=True)
class Utterance:
    """A normalised transcript plus derived views used by the grammar."""

    raw: str
    text: str
    segmented: str  # same as text but commas kept as " , " separators
    _num: str | None = field(default=None, repr=False)

    @property
    def num(self) -> str:
        """``text`` with spoken numbers converted to digits."""
        if self._num is None:
            self._num = words_to_numbers(self.text)
        return self._num

    @property
    def tokens(self) -> list[str]:
        return self.text.split()

    @classmethod
    def of(cls, raw: str) -> Utterance:
        seg = normalize(raw, keep_commas=True)
        text = " ".join(t for t in seg.split() if t != ",")
        return cls(raw=raw, text=text, segmented=seg)


def has_deixis(text: str) -> bool:
    return bool(DEICTIC.search(text))


def find_urlish(raw: str) -> list[str]:
    return _URLISH.findall(raw)


__all__ = [
    "DEICTIC",
    "Utterance",
    "find_urlish",
    "has_deixis",
    "looks_like_secret",
    "normalize",
    "redact_secrets",
]

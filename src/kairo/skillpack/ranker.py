"""Fast keyword ranker that picks the few skills relevant to a request.

The brain calls :func:`kairo.skillpack.match_skills` on every turn that reaches
the model, so this has to be cheap: an inverted index built once, a BM25
score over three weighted fields (name, trigger phrases, description) and a
bonus when a whole trigger phrase occurs in the request. No third-party
dependencies, no regex per document at query time.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Words that carry no routing signal. Deliberately small: "how", "show",
# "guide", "know" and "don't" style words matter for teaching skills.
STOPWORDS = frozenset(
    """a an and are as at be but by can could do for from has have i in is it its
    me my of on or our please so that the their them then this to up us use using
    want was we were what when where which will with would you your yours i'm
    im kairo hey just some any into about also""".split()
)

# Spoken shorthand and close synonyms, applied to query and documents alike.
ALIASES: dict[str, str] = {
    "insta": "instagram",
    "ig": "instagram",
    "yt": "youtube",
    "tiktoks": "tiktok",
    "tweet": "x",
    "twitter": "x",
    "pic": "image",
    "pics": "image",
    "photo": "image",
    "picture": "image",
    "vid": "video",
    "clip": "video",
    "footage": "video",
    "subtitle": "caption",
    "subs": "caption",
    "ppt": "powerpoint",
    "slide": "presentation",
    "deck": "presentation",
    "xlsx": "excel",
    "spreadsheet": "excel",
    "docx": "word",
    "mail": "email",
    "inbox": "email",
    "pc": "computer",
    "laptop": "computer",
    "dont": "not",
    "don't": "not",
    "cant": "not",
    "llm": "model",
}

_SUFFIXES = ("ings", "ing", "ies", "ers", "ed", "es", "er", "s")


def _stem(token: str) -> str:
    """Very small suffix stripper; keeps short words intact."""
    for suffix in _SUFFIXES:
        if len(token) > len(suffix) + 2 and token.endswith(suffix):
            stem = token[: -len(suffix)]
            if suffix == "ies":
                return stem + "y"
            if suffix in ("ing", "ed", "er") and len(stem) > 3 and stem[-1] == stem[-2]:
                return stem[:-1]  # cutting -> cut, trimmed -> trim
            return stem
    return token


def normalize(text: str) -> str:
    """Lowercase and collapse apostrophes so "don't" == "dont"."""
    return text.lower().replace("’", "'").replace("'", "")


def tokenize(text: str) -> list[str]:
    """Tokens used for indexing and querying (stopwords dropped, stemmed)."""
    out: list[str] = []
    for raw in _TOKEN_RE.findall(normalize(text)):
        raw = ALIASES.get(raw, raw)
        if raw in STOPWORDS:
            continue
        out.append(ALIASES.get(_stem(raw), _stem(raw)))
    return out


def _phrase_key(text: str) -> str:
    """Canonical form of a phrase for substring matching."""
    return " " + " ".join(_TOKEN_RE.findall(normalize(text))) + " "


@dataclass(frozen=True, slots=True)
class SkillDoc:
    """What the ranker needs to know about one skill."""

    name: str
    description: str
    triggers: tuple[str, ...] = ()
    path: Path | None = None
    summary: str = ""


@dataclass(frozen=True, slots=True)
class SkillMatch:
    """One ranked skill for a query.

    ``short_instructions`` is the one-paragraph summary the brain injects into
    the prompt (``kairo.assistant.prompt`` reads it first); the full body is
    fetched on demand with the ``skills.use`` tool.
    """

    name: str
    score: float
    description: str
    short_instructions: str = ""
    path: Path | None = None
    matched_terms: tuple[str, ...] = ()
    matched_phrases: tuple[str, ...] = ()


@dataclass(slots=True)
class _Indexed:
    doc: SkillDoc
    length: float
    phrases: tuple[tuple[str, str], ...]  # (canonical, original)
    terms: set[str] = field(default_factory=set)


class SkillRanker:
    """BM25-lite over name (x3), triggers (x2) and description (x1).

    Args:
        docs: Skills to index.
        k1, b: Standard BM25 parameters.
        phrase_bonus: Added once per trigger phrase found verbatim in the
            query (after normalisation). Multi-word phrases get a larger bonus.
    """

    NAME_WEIGHT = 3.0
    TRIGGER_WEIGHT = 2.0
    DESCRIPTION_WEIGHT = 1.0

    def __init__(
        self,
        docs: Iterable[SkillDoc],
        *,
        k1: float = 1.2,
        b: float = 0.5,
        phrase_bonus: float = 2.5,
    ) -> None:
        self._k1 = k1
        self._b = b
        self._phrase_bonus = phrase_bonus
        self._docs: list[_Indexed] = []
        self._postings: dict[str, list[tuple[int, float]]] = {}
        self._idf: dict[str, float] = {}
        self._phrase_first: dict[str, list[tuple[int, str, str]]] = {}
        self._build(list(docs))

    def __len__(self) -> int:
        return len(self._docs)

    def _build(self, docs: Sequence[SkillDoc]) -> None:
        tf_per_doc: list[dict[str, float]] = []
        for i, doc in enumerate(docs):
            tf: dict[str, float] = {}
            fields = (
                (doc.name.replace("-", " "), self.NAME_WEIGHT),
                (" ; ".join(doc.triggers), self.TRIGGER_WEIGHT),
                (doc.description, self.DESCRIPTION_WEIGHT),
            )
            for text, weight in fields:
                for tok in tokenize(text):
                    tf[tok] = tf.get(tok, 0.0) + weight
            phrases = tuple(
                (_phrase_key(p), p) for p in doc.triggers if len(_phrase_key(p)) > 2
            )
            self._docs.append(
                _Indexed(
                    doc=doc,
                    length=sum(tf.values()) or 1.0,
                    phrases=phrases,
                    terms=set(tf),
                )
            )
            tf_per_doc.append(tf)
            for canonical, original in phrases:
                first = canonical.split()[0]
                self._phrase_first.setdefault(first, []).append(
                    (i, canonical, original)
                )

        n = len(docs)
        avg = sum(d.length for d in self._docs) / n if n else 1.0
        for i, tf in enumerate(tf_per_doc):
            norm = self._k1 * (1 - self._b + self._b * self._docs[i].length / avg)
            for tok, f in tf.items():
                self._postings.setdefault(tok, []).append(
                    (i, f * (self._k1 + 1) / (f + norm))
                )
        for tok, posting in self._postings.items():
            df = len(posting)
            self._idf[tok] = math.log(1 + (n - df + 0.5) / (df + 0.5))

    def rank(
        self, query: str, *, top_k: int = 3, min_score: float = 0.5
    ) -> list[SkillMatch]:
        """Return up to ``top_k`` skills scoring at least ``min_score``."""
        if top_k <= 0 or not self._docs:
            return []
        scores: dict[int, float] = {}
        terms: dict[int, list[str]] = {}
        for tok in dict.fromkeys(tokenize(query)):
            idf = self._idf.get(tok)
            if idf is None:
                continue
            for i, weight in self._postings[tok]:
                scores[i] = scores.get(i, 0.0) + idf * weight
                terms.setdefault(i, []).append(tok)

        phrases: dict[int, list[str]] = {}
        canonical_query = _phrase_key(query)
        for word in set(canonical_query.split()):
            for i, canonical, original in self._phrase_first.get(word, ()):
                if canonical in canonical_query:
                    words = canonical.count(" ") - 1
                    bonus = self._phrase_bonus * (1.0 + 0.5 * max(0, words - 1))
                    scores[i] = scores.get(i, 0.0) + bonus
                    phrases.setdefault(i, []).append(original)

        ranked = sorted(
            (item for item in scores.items() if item[1] >= min_score),
            key=lambda item: (-item[1], self._docs[item[0]].doc.name),
        )[:top_k]
        return [
            SkillMatch(
                name=self._docs[i].doc.name,
                score=round(score, 4),
                description=self._docs[i].doc.description,
                short_instructions=self._docs[i].doc.summary
                or self._docs[i].doc.description,
                path=self._docs[i].doc.path,
                matched_terms=tuple(terms.get(i, ())),
                matched_phrases=tuple(phrases.get(i, ())),
            )
            for i, score in ranked
        ]


__all__ = [
    "ALIASES",
    "STOPWORDS",
    "SkillDoc",
    "SkillMatch",
    "SkillRanker",
    "normalize",
    "tokenize",
]

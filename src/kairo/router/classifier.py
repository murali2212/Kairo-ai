"""A tiny multinomial naive Bayes text classifier (pure Python, no numpy).

Features are word unigrams, word bigrams and a few shape markers (length
bucket, first word, number of action clauses). Training is incremental, so user
corrections can be added at any time without retraining from scratch.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable

_WORD = re.compile(r"[a-z0-9']+")
_ACTION_VERBS = frozenset(
    "open close send email message post write make create build edit find search "
    "summarize summarise translate book buy order install set play move rename "
    "download upload reply draft schedule compare research check read fill save "
    "plan organize organise clean fix debug code deploy add delete".split()
)


def features(text: str) -> list[str]:
    words = _WORD.findall(text.lower())
    feats = list(words)
    feats.extend(f"{a}_{b}" for a, b in zip(words, words[1:]))
    n = len(words)
    bucket = "xs" if n <= 3 else "s" if n <= 6 else "m" if n <= 12 else "l"
    feats.append(f"__len_{bucket}")
    if words:
        feats.append(f"__first_{words[0]}")
    verbs = sum(1 for w in words if w in _ACTION_VERBS)
    feats.append(f"__verbs_{min(verbs, 3)}")
    if n > 12:
        feats.append("__long")
    return feats


class NaiveBayes:
    """Multinomial naive Bayes with Laplace smoothing."""

    def __init__(self, alpha: float = 0.5) -> None:
        self.alpha = alpha
        self.counts: dict[str, Counter[str]] = {}
        self.totals: Counter[str] = Counter()
        self.docs: Counter[str] = Counter()
        self.vocab: set[str] = set()

    @property
    def labels(self) -> list[str]:
        return sorted(self.docs)

    def add(self, text: str, label: str, weight: int = 1) -> None:
        feats = features(text)
        bag = self.counts.setdefault(label, Counter())
        for f in feats:
            bag[f] += weight
        self.totals[label] += len(feats) * weight
        self.docs[label] += weight
        self.vocab.update(feats)

    def fit(self, data: Iterable[tuple[str, str]]) -> NaiveBayes:
        for text, label in data:
            self.add(text, label)
        return self

    def predict_proba(self, text: str) -> dict[str, float]:
        if not self.docs:
            return {}
        feats = features(text)
        n_docs = sum(self.docs.values())
        v = len(self.vocab) or 1
        scores: dict[str, float] = {}
        for label in self.docs:
            bag = self.counts[label]
            denom = self.totals[label] + self.alpha * v
            score = math.log(self.docs[label] / n_docs)
            for f in feats:
                score += math.log((bag.get(f, 0) + self.alpha) / denom)
            scores[label] = score
        top = max(scores.values())
        exp = {k: math.exp(s - top) for k, s in scores.items()}
        z = sum(exp.values())
        return {k: e / z for k, e in exp.items()}

    def predict(self, text: str) -> tuple[str, float]:
        proba = self.predict_proba(text)
        if not proba:
            raise ValueError("classifier has no training data")
        label = max(sorted(proba), key=lambda k: proba[k])
        return label, proba[label]


__all__ = ["NaiveBayes", "features"]

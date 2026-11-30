"""Keys and similarity for learned replays.

* ``phrase_key``: order-insensitive key of the words that matter ("um, can you
  launch my coding setup please" == "open coding setup my").
* ``similar``: weighted token-set similarity for paraphrases, gated by a
  threshold and by *hard* tokens: numbers, negations, directions and any word
  used in the learned actions must never differ.
* ``arg_order``: the action-argument words in the order the phrase says them, so
  "chrome left, edge right" never replays "edge left, chrome right".
* Slot swap: a learned phrase with one app in it becomes a template
  ("{app} on the left"), so another installed app replays the same steps.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Iterable

from kairo.assistant.interfaces import AppIndex

CANON = {
    "launch": "open",
    "start": "open",
    "run": "open",
    "fire": "open",
    "load": "open",
    "quit": "close",
    "exit": "close",
    "kill": "close",
    "shut": "close",
    "move": "put",
    "snap": "put",
    "place": "put",
    "throw": "put",
    "send": "put",
    "drag": "put",
    "shift": "put",
    "dock": "put",
    "centre": "center",
    "middle": "center",
    "fullscreen": "full",
    "minimise": "minimize",
    "maximise": "maximize",
    "create": "make",
    "apps": "app",
    "applications": "app",
}
STOP = frozenset(
    "the a an my our your to on in of for me us please up and with at side half "
    "screen window app application now again just real quick quickly some kairo hey "
    "ok okay so can you could would will i want need like do go be is".split()
)
SOFT = frozenset("today tonight right also then already all set".split())
HARD = frozenset(
    "not no never don't dont off on left right top bottom center full other second "
    "laptop external up down mute unmute next previous".split()
)
THRESHOLD = 0.85
_WORD = re.compile(r"[a-z0-9'+.-]+")


def content_tokens(text: str) -> list[str]:
    """Canonical words that matter, in phrase order."""
    out = []
    for w in _WORD.findall(text.lower()):
        w = CANON.get(w, w)
        if w in STOP and w not in HARD:
            continue
        out.append(w)
    return out


def phrase_key(text: str) -> str:
    return " ".join(sorted(set(content_tokens(text))))


def _action_words(actions: Iterable[dict[str, Any]]) -> set[str]:
    blob = json.dumps([a.get("args", {}) for a in actions], ensure_ascii=False)
    return {CANON.get(w, w) for w in _WORD.findall(blob.lower())}


def arg_order(text: str, actions: Iterable[dict[str, Any]]) -> list[str]:
    used = _action_words(actions)
    return [w for w in content_tokens(text) if w in used]


def similar(query: list[str], learned: list[str], hard: set[str]) -> float:
    """Weighted Jaccard of two token lists; 0 when a hard token differs."""
    a, b = set(query), set(learned)
    diff = a ^ b
    if any(w in HARD or w in hard or any(c.isdigit() for c in w) for w in diff):
        return 0.0

    def weight(words: set[str]) -> float:
        return sum(0.25 if w in SOFT else 1.0 for w in words)

    union = weight(a | b)
    return weight(a & b) / union if union else 0.0


def hard_words(actions: Iterable[dict[str, Any]]) -> set[str]:
    return _action_words(actions)


# ----------------------------------------------------------------- slot swap

_APP_KEYS = ("name", "app")


def apps_in_actions(actions: Iterable[dict[str, Any]]) -> set[str]:
    found: set[str] = set()
    for a in actions:
        args = a.get("args", {})
        if a.get("tool", "").startswith(("apps.", "windows.")):
            for k in _APP_KEYS:
                v = args.get(k)
                if isinstance(v, str) and v != "active":
                    found.add(v)
            for item in args.get("items", []) or []:
                if isinstance(item, dict) and isinstance(item.get("app"), str):
                    found.add(item["app"])
    return found


def make_template(
    phrase: str, actions: list[dict[str, Any]], apps: AppIndex
) -> tuple[str, str]:
    """("{app} on the left", "Google Chrome") when exactly one app is named."""
    targets = apps_in_actions(actions)
    if len(targets) != 1:
        return "", ""
    (target,) = targets
    toks = phrase.split()
    spans = []
    for n in (3, 2, 1):
        for i in range(len(toks) - n + 1):
            if apps.resolve(" ".join(toks[i : i + n])) == target:
                spans.append((i, n))
    if not spans:
        return "", ""
    i, n = spans[0]
    for j, m in spans[1:]:
        if j + m <= i or j >= i + n:
            return "", ""  # the app is named twice
    template = toks[:i] + ["{app}"] + toks[i + n :]
    return " ".join(template), target


def match_template(tokens: list[str], template: str) -> str | None:
    """The span of ``tokens`` standing where ``{app}`` is, or None."""
    parts = template.split()
    if "{app}" not in parts:
        return None
    k = parts.index("{app}")
    head, tail = parts[:k], parts[k + 1 :]
    span = len(tokens) - len(head) - len(tail)
    if not 1 <= span <= 3:
        return None
    if tokens[: len(head)] != head or (tail and tokens[-len(tail) :] != tail):
        return None
    return " ".join(tokens[len(head) : len(head) + span])


def swap_app(actions: list[dict[str, Any]], old: str, new: str) -> list[dict[str, Any]]:
    out = copy.deepcopy(actions)
    for a in out:
        args = a.get("args", {})
        for k in _APP_KEYS:
            if args.get(k) == old:
                args[k] = new
        for item in args.get("items", []) or []:
            if isinstance(item, dict) and item.get("app") == old:
                item["app"] = new
    return out


__all__ = [
    "THRESHOLD",
    "apps_in_actions",
    "arg_order",
    "content_tokens",
    "hard_words",
    "make_template",
    "match_template",
    "phrase_key",
    "similar",
    "swap_app",
]

"""Instant-grammar core: parse results, the rule pipeline and compound commands.

Each rule is a function ``(Utterance, Ctx) -> Parse | None`` anchored at both
ends of the clause, so a rule only fires on a whole command ("close the deal with
John" never matches ``close <app>`` because "the deal with john" is no app).

Deixis guard: a clause containing "this/that/it/here/..." is rejected unless the
rule that matched marks the parse ``deixis_ok`` (well-defined cases such as
"pause it" or "close this window").

Compound commands ("open spotify and play blinding lights", "chrome on the left
and edge on the right") are split on and/then/commas; *every* part must parse or
the whole utterance is handed to the AI. Several window placements merge into one
``windows.layout``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from kairo.assistant.interfaces import AppIndex
from kairo.reflex.text import Utterance, has_deixis

MAX_TOKENS = 24
MAX_PARTS = 4


@dataclass(slots=True)
class Step:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Parse:
    intent: str
    steps: list[Step]
    reply: str = ""
    slots: dict[str, Any] = field(default_factory=dict)
    deixis_ok: bool = False
    app: str | None = None  # antecedent for "it" in a following clause
    compoundable: bool = True  # may appear as one part of a compound command


@dataclass(slots=True)
class Ctx:
    apps: AppIndex
    now: Callable[[], datetime]
    prev_app: str | None = None


Rule = Callable[[Utterance, Ctx], "Parse | None"]

ACTIVE_WORDS = frozenset(
    {
        "it",
        "this",
        "this window",
        "that window",
        "the window",
        "current window",
        "the current window",
        "active window",
        "the active window",
        "this app",
        "the app",
    }
)


def target_app(slot: str, ctx: Ctx) -> str | None:
    """Spoken window target -> app name, ``"active"``, or None if unknown."""
    slot = slot.strip()
    if slot in ACTIVE_WORDS:
        if slot == "it" and ctx.prev_app:
            return ctx.prev_app
        return "active"
    if has_deixis(slot):
        return None
    return ctx.apps.resolve(slot)


_SPLIT = re.compile(
    r"\s*(?:\s,\s|\band then\b|\bthen\b|\band also\b|\band\b|\bafter that\b|"
    r"\balso\b)\s*"
)
_CARRY_VERBS = frozenset(
    {
        "open",
        "launch",
        "start",
        "close",
        "quit",
        "minimize",
        "minimise",
        "maximize",
        "maximise",
        "exit",
    }
)
_STARTS_WITH_VERB = re.compile(
    r"^(?:open|launch|start|close|quit|exit|put|move|snap|play|pause|set|turn|mute|"
    r"unmute|switch|minimi[sz]e|maximi[sz]e|go|show|lock|take|make|resume|skip|"
    r"enable|disable|toggle|increase|decrease|lower|raise)\b"
)


class Grammar:
    """Ordered rule pipeline with compound handling."""

    def __init__(self, rules: list[Rule]) -> None:
        self.rules = rules

    def parse_clause(self, u: Utterance, ctx: Ctx) -> Parse | None:
        if not u.text or len(u.tokens) > MAX_TOKENS:
            return None
        deictic = has_deixis(u.text)
        for rule in self.rules:
            p = rule(u, ctx)
            if p is not None:
                if deictic and not p.deixis_ok:
                    return None
                return p
        return None

    def parse(self, u: Utterance, ctx: Ctx) -> Parse | None:
        p = self.parse_clause(u, ctx)
        if p is not None:
            return p
        return self._compound(u, ctx)

    def _compound(self, u: Utterance, ctx: Ctx) -> Parse | None:
        parts = [s for s in _SPLIT.split(u.segmented) if s]
        parts = [p.strip(" ,") for p in parts if p.strip(" ,")]
        if not 2 <= len(parts) <= MAX_PARTS:
            return None
        parses: list[Parse] = []
        local = Ctx(apps=ctx.apps, now=ctx.now, prev_app=None)
        prev_verb = ""
        for part in parts:
            p = self.parse_clause(Utterance.of(part), local)
            if p is None and prev_verb and not _STARTS_WITH_VERB.match(part):
                p = self.parse_clause(Utterance.of(f"{prev_verb} {part}"), local)
            if p is None or not p.compoundable:
                return None
            first = part.split()[0]
            if first in _CARRY_VERBS:
                prev_verb = first
            if p.app:
                local.prev_app = p.app
            parses.append(p)
        return _merge(parses)


def _merge(parses: list[Parse]) -> Parse:
    steps: list[Step] = []
    replies: list[str] = []
    opened_spotify = False
    for p in parses:
        for step in p.steps:
            if step.tool == "apps.open" and step.args.get("name") == "Spotify":
                opened_spotify = True
            if (
                step.tool == "media.play"
                and opened_spotify
                and step.args.get("service") == "auto"
            ):
                step.args["service"] = "spotify"
            steps.append(step)
        if p.reply:
            replies.append(p.reply)
    places = [s for s in steps if s.tool == "windows.place"]
    if len(places) >= 2:
        items = [dict(s.args) for s in places]
        first = steps.index(places[0])
        rest = [s for s in steps if s.tool != "windows.place"]
        layout = Step("windows.layout", {"items": items})
        before = [s for s in rest if steps.index(s) < first]
        after = [s for s in rest if steps.index(s) > first]
        steps = before + [layout] + after
    return Parse(
        intent="compound",
        steps=steps,
        reply=" ".join(replies),
        slots={"parts": [p.intent for p in parses]},
    )


__all__ = [
    "ACTIVE_WORDS",
    "Ctx",
    "Grammar",
    "Parse",
    "Rule",
    "Step",
    "target_app",
]

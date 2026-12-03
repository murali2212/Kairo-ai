"""The Reflex engine: zero-AI fast path, learned replay and named shortcuts.

Order of checks for a final transcript (precision first):

1. Secret guard: anything key-like is redacted and never echoed or stored.
2. Teaching ("when I say X, ...") and forgetting ("forget X").
3. Exact replay: a named shortcut or a learned phrase with the same key.
4. Instant grammar (``kairo.reflex.rules_*``).
5. Fuzzy replay: paraphrase similarity, then app slot swap.

Exact replay runs before the grammar so a user-taught "focus mode" beats the
built-in Focus toggle; fuzzy replay runs after it so a near-match never steals
a command the grammar understands exactly.
"""

from __future__ import annotations

import copy
import json
import re
import time
from datetime import datetime
from typing import Any, Callable, Sequence

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    UNDO_ARG,
    Action,
    ActionResult,
    Intent,
    Origin,
    ReflexResult,
    RiskLevel,
)
from kairo.assistant.interfaces import AppIndex
from kairo.reflex import matching
from kairo.reflex.grammar import Ctx, Grammar, Parse
from kairo.reflex.rules_apps import (
    rule_close,
    rule_dashboard,
    rule_hotkey,
    rule_open,
    rule_windows,
)
from kairo.reflex.rules_assist import (
    rule_control,
    rule_extend,
    rule_keys,
    rule_math,
    rule_models,
    secret_parse,
)
from kairo.reflex.rules_media import rule_media, rule_volume_brightness
from kairo.reflex.rules_system import rule_info, rule_power, rule_timer, rule_toggle
from kairo.reflex.shortcuts import parse_forget, parse_teach, trigger_names
from kairo.reflex.store import Entry, ReplayStore
from kairo.reflex.text import (
    Utterance,
    has_deixis,
    looks_like_secret,
    redact_secrets,
)

MAX_INPUT_CHARS = 400
MAX_LEARN_TOKENS = 16
RESERVED_TOOLS = frozenset(
    {
        "assistant.cancel",
        "assistant.undo",
        "system.power",
        "system.lock",
        "keys.request",
        "keys.remove",
        "models.switch",
        "models.use_local",
        "models.use_cloud",
        "extend.inspect_repo",
        "extend.install_repo",
        "extend.remove",
    }
)
"""Built-in phrases that reach these tools can never be redefined by a taught
shortcut: "stop", "undo" and the model/key/extension commands must always do
what they say, whoever taught Kairo a new phrase."""

RULES = [
    rule_control,
    rule_keys,
    rule_models,
    rule_dashboard,
    rule_extend,
    rule_hotkey,
    rule_power,
    rule_toggle,
    rule_volume_brightness,
    rule_media,
    rule_timer,
    rule_info,
    rule_math,
    rule_windows,
    rule_close,
    rule_open,
]

_HINT_OPEN = re.compile(r"^(?:open|launch|start)\s+(?P<slot>[a-z0-9 .'+-]{2,40})$")


def replayable(tool: str, args: dict[str, Any]) -> bool:
    """May this action be learned and replayed without AI?"""
    spec = TOOL_CATALOG.get(tool)
    if spec is None or not spec.replayable or spec.reads_context:
        return False
    if spec.risk > RiskLevel.L1 or UNDO_ARG in args:
        return False
    try:
        json.dumps(args)
    except (TypeError, ValueError):
        return False
    return True


class Reflex:
    """Implements :class:`kairo.assistant.interfaces.ReflexEngine`."""

    def __init__(
        self,
        *,
        app_index: AppIndex,
        store: ReplayStore,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.apps = app_index
        self.store = store
        self.clock = clock
        self.grammar = Grammar(list(RULES))

    # ------------------------------------------------------------ public API

    def handle(self, text: str, *, origin: Origin = Origin.VOICE) -> ReflexResult:
        """Zero-AI fast path for a final transcript (see module docstring)."""
        return self._run(text, origin, dry=False)

    def preview(self, text: str) -> ReflexResult:
        """Parse a (partial) transcript without saving or forgetting anything."""
        return self._run(text, Origin.VOICE, dry=True)

    def learn(
        self, text: str, actions: Sequence[Action], results: Sequence[ActionResult]
    ) -> bool:
        """Save a successful AI-handled turn as a replay (True when newly saved)."""
        if not text or len(text) > MAX_INPUT_CHARS or looks_like_secret(text):
            return False
        u = Utterance.of(text)
        if not u.text or has_deixis(u.text) or len(u.tokens) > MAX_LEARN_TOKENS:
            return False
        key = matching.phrase_key(u.text)
        if not key:
            return False
        if any((not r.ok) or r.verified is False for r in results):
            self._invalidate_key(key)
            return False
        if not actions or len(actions) != len(results):
            return False
        if any(a.tainted or not replayable(a.tool, a.args) for a in actions):
            return False
        if parse_teach(u.segmented) is not None or parse_forget(u.text) is not None:
            return False
        if self._find_named(u.text) is not None:
            return False  # a user-taught shortcut owns this phrase
        if self.grammar.parse(u, self._ctx()) is not None:
            return False  # the grammar already does this instantly
        steps = [{"tool": a.tool, "args": copy.deepcopy(dict(a.args))} for a in actions]
        existing = self.store.get(key)
        if existing is not None and (
            existing.kind == "shortcut" or existing.actions == steps
        ):
            return False
        template, app = matching.make_template(u.text, steps, self.apps)
        reply = " ".join(r.message for r in results if r.message).strip() or "Done."
        entry = Entry(
            key=key,
            phrase=u.text,
            actions=steps,
            reply=reply,
            kind="learned",
            template=template,
            app=app,
            order=matching.arg_order(u.text, steps),
        )
        return self.store.put(entry)

    def forget(self, text: str) -> bool:
        """Forget a named shortcut or a learned phrase."""
        u = Utterance.of(text)
        name = parse_forget(u.text) or u.text
        entry = self._find_named(name) or self.store.get(matching.phrase_key(name))
        return self.store.remove(entry.key) if entry else False

    def invalidate(self, replay_key: str) -> bool:
        """A replay failed verification: drop it so the AI's next success replaces it.

        User-taught shortcuts are kept (the user asked for them by name).
        """
        return self._invalidate_key(replay_key)

    # ------------------------------------------------------------ internals

    def _ctx(self) -> Ctx:
        return Ctx(apps=self.apps, now=self.clock)

    def _invalidate_key(self, key: str) -> bool:
        entry = self.store.get(key)
        if entry is None or entry.kind == "shortcut":
            return False
        return self.store.remove(key)

    def _run(self, text: str, origin: Origin, *, dry: bool) -> ReflexResult:
        t0 = time.perf_counter()
        res = self._dispatch(text, origin, dry=dry)
        res.elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return res

    def _dispatch(self, text: str, origin: Origin, *, dry: bool) -> ReflexResult:
        if not text or not text.strip() or len(text) > MAX_INPUT_CHARS:
            return ReflexResult(handled=False)
        if looks_like_secret(text):
            p = secret_parse(Utterance.of(redact_secrets(text)))
            return self._result(p, origin, source="grammar")
        u = Utterance.of(text)
        if not u.text:
            return ReflexResult(handled=False)
        taught = self._teach(u, origin, dry=dry)
        if taught is not None:
            return taught
        forgot = self._forget_cmd(u, dry=dry)
        if forgot is not None:
            return forgot
        entry = self._exact(u)
        if entry is not None:
            return self._replay(entry, entry.actions, origin, reply=entry.reply)
        p = self.grammar.parse(u, self._ctx())
        if p is not None:
            return self._result(p, origin, source="grammar")
        fuzzy = self._fuzzy(u)
        if fuzzy is not None:
            entry, actions, reply = fuzzy
            return self._replay(entry, actions, origin, reply=reply)
        return ReflexResult(handled=False, intent=self._hint(u))

    def _result(self, p: Parse, origin: Origin, *, source: str) -> ReflexResult:
        actions = [
            Action(tool=s.tool, args=copy.deepcopy(s.args), origin=origin)
            for s in p.steps
        ]
        return ReflexResult(
            handled=True,
            actions=actions,
            reply=p.reply,
            intent=Intent(name=p.intent, slots=dict(p.slots), source=source),
        )

    def _replay(
        self,
        entry: Entry,
        actions: list[dict[str, Any]],
        origin: Origin,
        *,
        reply: str,
    ) -> ReflexResult:
        acts = [
            Action(tool=a["tool"], args=copy.deepcopy(a["args"]), origin=Origin.REPLAY)
            for a in actions
        ]
        if origin == Origin.REMOTE:
            for a in acts:
                a.origin = Origin.REMOTE  # remote requests keep the stricter origin
        name = "shortcut" if entry.kind == "shortcut" else "replay"
        return ReflexResult(
            handled=True,
            actions=acts,
            reply=reply,
            intent=Intent(name=name, slots={"phrase": entry.phrase}, source="replay"),
            replay_key=entry.key,
        )

    # ---- teaching / forgetting

    def _reserved(self, name: str) -> bool:
        """Does the built-in grammar already give *name* a protected meaning?"""
        p = self.grammar.parse(Utterance.of(name), self._ctx())
        return p is not None and any(s.tool in RESERVED_TOOLS for s in p.steps)

    def _teach(self, u: Utterance, origin: Origin, *, dry: bool) -> ReflexResult | None:
        splits = parse_teach(u.segmented)
        if splits is None:
            return None
        if origin is Origin.REMOTE:  # a phone must not plant triggers for the PC
            return ReflexResult(
                handled=True, reply="I can only learn new phrases from you at the PC."
            )
        for name, body in splits:
            if self._reserved(name):
                return ReflexResult(
                    handled=True, reply=f"I can't change what “{name}” does."
                )
            p = self.grammar.parse(Utterance.of(body), self._ctx())
            if p is None or not p.steps:
                continue
            if not all(replayable(s.tool, s.args) for s in p.steps):
                continue
            steps = [{"tool": s.tool, "args": copy.deepcopy(s.args)} for s in p.steps]
            if not dry:
                self.store.put(
                    Entry(
                        key=_shortcut_key(name),
                        phrase=name,
                        actions=steps,
                        reply=p.reply or "Done.",
                        kind="shortcut",
                    )
                )
            reply = f"Okay. When you say “{name}”, I'll do that: {p.reply}".strip()
            return ReflexResult(
                handled=True,
                reply=reply,
                intent=Intent(
                    name="reflex.teach",
                    slots={"name": name, "steps": [s.tool for s in p.steps]},
                ),
            )
        return ReflexResult(handled=False)  # a teaching request the AI must handle

    def _forget_cmd(self, u: Utterance, *, dry: bool) -> ReflexResult | None:
        name = parse_forget(u.text)
        if not name:
            return None
        entry = self._find_named(name)
        if entry is None:
            return None
        if not dry:
            self.store.remove(entry.key)
        return ReflexResult(
            handled=True,
            reply=f"Forgot “{entry.phrase}”.",
            intent=Intent(name="reflex.forget", slots={"name": entry.phrase}),
        )

    def _find_named(self, name: str) -> Entry | None:
        for cand in trigger_names(name):
            entry = self.store.get(_shortcut_key(cand))
            if entry is not None:
                return entry
        return None

    # ---- matching

    def _exact(self, u: Utterance) -> Entry | None:
        named = self._find_named(u.text)
        if named is not None:
            return None if self._reserved(u.text) else named
        if has_deixis(u.text):
            return None
        entry = self.store.get(matching.phrase_key(u.text))
        if entry is None or entry.kind != "learned":
            return None
        if matching.arg_order(u.text, entry.actions) != entry.order:
            return None
        return entry

    def _fuzzy(self, u: Utterance) -> tuple[Entry, list[dict[str, Any]], str] | None:
        if has_deixis(u.text):
            return None
        entries = [e for e in self.store.entries() if e.kind == "learned"]
        if not entries:
            return None
        query = matching.content_tokens(u.text)
        best: tuple[float, Entry] | None = None
        for e in entries:
            learned = matching.content_tokens(e.phrase)
            score = matching.similar(query, learned, matching.hard_words(e.actions))
            if score >= matching.THRESHOLD and (best is None or score > best[0]):
                if matching.arg_order(u.text, e.actions) == e.order:
                    best = (score, e)
        if best is not None:
            return best[1], best[1].actions, best[1].reply
        tokens = u.text.split()
        for e in entries:
            if not e.template:
                continue
            span = matching.match_template(tokens, e.template)
            if span is None:
                continue
            new_app = self.apps.resolve(span)
            if new_app and new_app != e.app:
                swapped = matching.swap_app(e.actions, e.app, new_app)
                return e, swapped, e.reply.replace(e.app, new_app)
        return None

    def _hint(self, u: Utterance) -> Intent | None:
        m = _HINT_OPEN.match(u.text)
        if m and not has_deixis(u.text) and len(m.group("slot").split()) <= 4:
            return Intent(
                name="apps.open", slots={"name": m.group("slot")}, confidence=0.3
            )
        return None


def _shortcut_key(name: str) -> str:
    return "shortcut:" + " ".join(name.lower().split())


__all__ = ["RULES", "Reflex", "replayable"]

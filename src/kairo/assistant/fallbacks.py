"""Safe stand-ins used when a real subsystem is not installed or fails to load.

Each class satisfies the protocol in :mod:`kairo.assistant.interfaces` and
errs on the side of doing nothing: no reflexes, no model, no audio, and a
conservative Guardian that never auto-approves anything consequential.
"""

from __future__ import annotations

import logging
import re
from collections import deque
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping, Optional, Sequence

from kairo.assistant.contracts import (
    Action,
    ActionResult,
    Decision,
    Origin,
    PolicyDecision,
    ReflexResult,
    RiskLevel,
    Route,
    RouteDecision,
    default_risk,
)
from kairo.assistant.interfaces import (
    ChatEvent,
    ChatMessage,
    RouteContext,
    TranscriptHandler,
)

logger = logging.getLogger(__name__)


class NullReflex:
    """Reflex that never handles anything (everything goes to the router)."""

    def handle(self, text: str, *, origin: Origin = Origin.VOICE) -> ReflexResult:
        return ReflexResult(handled=False)

    def learn(
        self, text: str, actions: Sequence[Action], results: Sequence[ActionResult]
    ) -> bool:
        return False

    def forget(self, text: str) -> bool:
        return False


_AGENT_WORDS = re.compile(
    r"\b(research|summari[sz]e|write (?:a|an|the)|draft|email|report|code|build|"
    r"in the background|and then)\b",
    re.IGNORECASE,
)
_SHOW_WORDS = re.compile(
    r"\b(teach me|show me|how do i|where is|guide me|draw|explain)\b", re.IGNORECASE
)


class RuleRouter:
    """Minimal keyword router used when ``kairo.router`` is unavailable."""

    _ORDER = (Route.EASY, Route.SHOW, Route.WORK, Route.AGENT)

    def route(self, text: str, ctx: RouteContext | None = None) -> RouteDecision:
        if _SHOW_WORDS.search(text):
            return RouteDecision(Route.SHOW, "vision", "show keywords", 1200.0)
        if _AGENT_WORDS.search(text) and len(text.split()) > 6:
            return RouteDecision(Route.AGENT, "smart", "long task keywords", 4000.0)
        if len(text.split()) > 25:
            return RouteDecision(Route.WORK, "smart", "long request", 2500.0)
        return RouteDecision(Route.EASY, "fast", "default", 600.0)

    def escalate(self, decision: RouteDecision, reason: str) -> RouteDecision | None:
        if decision.model_role == "fast":
            return RouteDecision(Route.WORK, "smart", f"escalated: {reason}", 2500.0)
        return None


class ConservativeGuardian:
    """Catalog-risk policy with an in-memory journal.

    L0 and L1 are allowed (L1 from a remote origin needs confirmation), L2 and
    tainted L1+ need confirmation, L3 is blocked. Unknown tools are L2.
    """

    def __init__(self, journal_size: int = 200) -> None:
        self._halted = False
        self._journal: deque[tuple[Action, PolicyDecision, ActionResult | None]] = (
            deque(maxlen=journal_size)
        )
        self._undone: set[str] = set()

    def authorize(self, action: Action) -> PolicyDecision:
        level = default_risk(action.tool)
        if self._halted:
            return PolicyDecision(Decision.BLOCK, level, "Kairo is stopped", "halted")
        if level >= RiskLevel.L3:
            return PolicyDecision(Decision.BLOCK, level, "forbidden action", "l3")
        if level == RiskLevel.L2 or (action.tainted and level >= RiskLevel.L1):
            return PolicyDecision(Decision.CONFIRM, level, "consequential", "l2")
        if action.origin == Origin.REMOTE and level >= RiskLevel.L1:
            return PolicyDecision(Decision.CONFIRM, level, "remote origin", "remote")
        return PolicyDecision(Decision.ALLOW, level, "auto", "auto")

    def record(
        self, action: Action, decision: PolicyDecision, result: ActionResult | None
    ) -> None:
        self._journal.append((action, decision, result))

    def last_undoable(self) -> Optional[tuple[Action, ActionResult]]:
        for action, _decision, result in reversed(self._journal):
            if (
                result is not None
                and result.ok
                and result.undo is not None
                and action.action_id not in self._undone
            ):
                return action, result
        return None

    def mark_undone(self, action_id: str) -> None:
        """Optional hook the executor calls after a successful undo."""
        self._undone.add(action_id)

    def panic(self) -> None:
        self._halted = True

    @property
    def is_halted(self) -> bool:
        return self._halted

    def resume(self) -> None:
        self._halted = False


class NullModelHub:
    """Hub with no models: every stream yields one error event."""

    def __init__(self, message: str = "no model is configured") -> None:
        self._message = message

    async def stream(
        self,
        role: str,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[Mapping[str, Any]] = (),
        max_tokens: int = 1024,
        temperature: float = 0.3,
    ) -> AsyncIterator[ChatEvent]:
        yield ChatEvent(kind="error", error=self._message)

    def current(self) -> Mapping[str, list[str]]:
        return {}


class EchoModelHub:
    """Deterministic offline hub for ``--fake`` runs: answers by echoing."""

    async def stream(
        self,
        role: str,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[Mapping[str, Any]] = (),
        max_tokens: int = 1024,
        temperature: float = 0.3,
    ) -> AsyncIterator[ChatEvent]:
        last = next((m.content for m in reversed(messages) if m.role == "user"), "")
        for word in f"(fake {role} model) You said: {last}".split(" "):
            yield ChatEvent(kind="token", text=word + " ", model="fake:echo")
        yield ChatEvent(kind="done", model="fake:echo")

    def current(self) -> Mapping[str, list[str]]:
        return {role: ["fake:echo"] for role in ("fast", "smart", "vision", "code")}


class TextVoice:
    """Voice engine without audio: "speaking" hands the text to a sink."""

    def __init__(self, sink: Callable[[str], Awaitable[None] | None] | None = None):
        self._sink = sink
        self._speaking = False
        self._interrupted = False
        self.spoken: list[str] = []

    async def start(self, on_transcript: TranscriptHandler) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def speak(
        self, text: AsyncIterator[str] | str, *, interruptible: bool = True
    ) -> None:
        self._speaking = True
        self._interrupted = False
        try:
            if isinstance(text, str):
                full = text
            else:
                parts: list[str] = []
                async for chunk in text:
                    if self._interrupted:
                        break
                    parts.append(chunk)
                full = "".join(parts)
            full = full.strip()
            if full:
                self.spoken.append(full)
                if self._sink is not None:
                    out = self._sink(full)
                    if out is not None:
                        await out
        finally:
            self._speaking = False

    async def interrupt(self) -> None:
        self._interrupted = True

    @property
    def is_speaking(self) -> bool:
        return self._speaking


__all__ = [
    "ConservativeGuardian",
    "EchoModelHub",
    "NullModelHub",
    "NullReflex",
    "RuleRouter",
    "TextVoice",
]

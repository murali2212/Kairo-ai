"""Deterministic fakes for the assistant-core tests."""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Callable, Mapping, Sequence

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    Action,
    ActionResult,
    ActionSpec,
    Decision,
    Origin,
    PolicyDecision,
    ReflexResult,
    RiskLevel,
    Route,
    RouteDecision,
    UndoToken,
)
from kairo.assistant.fallbacks import ConservativeGuardian
from kairo.assistant.interfaces import ChatEvent, ChatMessage, RouteContext


class FakeProvider:
    """Provider for a set of catalog tools that records every call."""

    def __init__(
        self,
        tools: Sequence[str],
        *,
        behaviour: Mapping[str, Callable[[Action], Any]] | None = None,
        specs: Sequence[ActionSpec] | None = None,
    ) -> None:
        self._specs = list(specs) if specs else [TOOL_CATALOG[t] for t in tools]
        self.behaviour = dict(behaviour or {})
        self.calls: list[Action] = []

    def specs(self) -> Sequence[ActionSpec]:
        return self._specs

    async def run(self, action: Action) -> ActionResult:
        self.calls.append(action)
        fn = self.behaviour.get(action.tool)
        if fn is not None:
            out = fn(action)
            if asyncio.iscoroutine(out):
                out = await out
            return out
        if "_undo" in action.args:
            return ActionResult(ok=True, message=f"Reverted {action.tool}.")
        undo = None
        if TOOL_CATALOG.get(action.tool) and TOOL_CATALOG[action.tool].undoable:
            undo = UndoToken(action.tool, {"args": dict(action.args)}, "that")
        name = action.args.get("name") or action.args.get("app") or action.tool
        return ActionResult(ok=True, message=f"Done {name}.", undo=undo)


class FakeGuardian(ConservativeGuardian):
    """Conservative guardian with overridable decisions per tool."""

    def __init__(self, overrides: Mapping[str, Decision] | None = None) -> None:
        super().__init__()
        self.overrides = dict(overrides or {})
        self.records: list[tuple[Action, PolicyDecision, ActionResult | None]] = []

    def authorize(self, action: Action) -> PolicyDecision:
        if action.tool in self.overrides:
            d = self.overrides[action.tool]
            return PolicyDecision(d, RiskLevel.L2, f"{d.value} by test", "test")
        return super().authorize(action)

    def record(self, action, decision, result) -> None:  # type: ignore[no-untyped-def]
        self.records.append((action, decision, result))
        super().record(action, decision, result)


class FakeReflex:
    def __init__(self, table: Mapping[str, ReflexResult] | None = None) -> None:
        self.table = dict(table or {})
        self.learned: list[tuple[str, list[Action], list[ActionResult]]] = []

    def handle(self, text: str, *, origin: Origin = Origin.VOICE) -> ReflexResult:
        hit = self.table.get(text.lower().strip())
        if hit is None:
            return ReflexResult(handled=False)
        # fresh Action objects each call
        return ReflexResult(
            handled=True,
            actions=[Action(a.tool, dict(a.args)) for a in hit.actions],
            reply=hit.reply,
        )

    def learn(self, text, actions, results) -> bool:  # type: ignore[no-untyped-def]
        self.learned.append((text, list(actions), list(results)))
        return True

    def forget(self, text: str) -> bool:
        return False


class FakeRouter:
    def __init__(self, decision: RouteDecision | None = None) -> None:
        self.decision = decision or RouteDecision(Route.EASY, "fast", "test", 300.0)
        self.escalations = 0

    def route(self, text: str, ctx: RouteContext | None = None) -> RouteDecision:
        return self.decision

    def escalate(self, decision: RouteDecision, reason: str) -> RouteDecision | None:
        self.escalations += 1
        if decision.model_role == "smart":
            return None
        return RouteDecision(Route.WORK, "smart", "escalated", 2000.0)


Script = Sequence[ChatEvent]


class ScriptedHub:
    """ModelHub that replays one scripted event list per ``stream`` call."""

    def __init__(self, scripts: Sequence[Script], *, delay: float = 0.0) -> None:
        self.scripts = list(scripts)
        self.calls: list[tuple[str, list[ChatMessage], list[Mapping[str, Any]]]] = []
        self.delay = delay

    async def stream(
        self,
        role: str,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[Mapping[str, Any]] = (),
        max_tokens: int = 1024,
        temperature: float = 0.3,
    ) -> AsyncIterator[ChatEvent]:
        self.calls.append((role, list(messages), list(tools)))
        script = self.scripts.pop(0) if self.scripts else [ChatEvent("done")]
        for ev in script:
            if self.delay:
                await asyncio.sleep(self.delay)
            yield ev

    def current(self) -> Mapping[str, list[str]]:
        return {"fast": ["fake:fast"], "smart": ["fake:smart"]}


class FakeVoice:
    """Voice engine that 'plays' text chunk by chunk with an optional delay."""

    def __init__(self, chunk_delay: float = 0.0) -> None:
        self.spoken: list[str] = []
        self.chunks: list[list[str]] = []
        self.interrupts = 0
        self.chunk_delay = chunk_delay
        self._speaking = False
        self._stop = asyncio.Event()
        self.on_transcript = None

    async def start(self, on_transcript) -> None:  # type: ignore[no-untyped-def]
        self.on_transcript = on_transcript

    async def stop(self) -> None:
        return None

    async def speak(self, text, *, interruptible: bool = True) -> None:  # type: ignore[no-untyped-def]
        self._speaking = True
        self._stop = asyncio.Event()
        parts: list[str] = []
        try:
            if isinstance(text, str):
                parts.append(text)
            else:
                async for chunk in text:
                    if self._stop.is_set():
                        break
                    parts.append(chunk)
                    if self.chunk_delay:
                        await asyncio.sleep(self.chunk_delay)
        finally:
            self._speaking = False
            self.chunks.append(parts)
            self.spoken.append("".join(parts).strip())

    async def interrupt(self) -> None:
        self.interrupts += 1
        self._stop.set()

    @property
    def is_speaking(self) -> bool:
        return self._speaking


def tok(text: str) -> ChatEvent:
    return ChatEvent("token", text=text)

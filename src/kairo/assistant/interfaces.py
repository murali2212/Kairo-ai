"""Public entry points each Kairo subsystem must expose.

The assistant daemon (``kairo.assistant``) wires subsystems together only
through these protocols, so each subsystem can be built and tested on its own
and swapped for a fake in tests. Implementations live in their own packages:

==================  =====================================================
Protocol            Implemented by
==================  =====================================================
``ReflexEngine``    ``kairo.reflex``  (``kairo.reflex.build_reflex``)
``RouterEngine``    ``kairo.router``  (``kairo.router.build_router``)
``GuardianEngine``  ``kairo.guardian`` (``kairo.guardian.build_guardian``)
``ToolProvider``    ``kairo.hands``, ``kairo.models``, ``kairo.eyes``,
                    ``kairo.extend`` (``build_providers()`` in each)
``ModelHub``        ``kairo.models``  (``kairo.models.build_model_hub``)
``VoiceEngine``     ``kairo.voice``   (``kairo.voice.build_voice``)
``AppIndex``        ``kairo.hands``   (``kairo.hands.build_app_index``)
==================  =====================================================

Factories take keyword-only options and must accept ``fake=True`` (or a
``platform="fake"`` equivalent) to build a deterministic, side-effect-free
instance for tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import (
    Any,
    AsyncIterator,
    Awaitable,
    Callable,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    runtime_checkable,
)

from kairo.assistant.contracts import (
    Action,
    ActionResult,
    Origin,
    PolicyDecision,
    ReflexResult,
    RouteDecision,
    Transcript,
)

# ---------------------------------------------------------------------------
# Reflex and routing
# ---------------------------------------------------------------------------


@runtime_checkable
class AppIndex(Protocol):
    """Resolves spoken app names ("chrome", "vs code") to installed apps."""

    def resolve(self, spoken: str) -> Optional[str]:
        """Return the canonical app name, or None if nothing plausible is installed."""

    def names(self) -> Sequence[str]: ...


@runtime_checkable
class ReflexEngine(Protocol):
    def handle(self, text: str, *, origin: Origin = Origin.VOICE) -> ReflexResult:
        """Zero-AI fast path for a FINAL transcript. Must return within ~5 ms."""

    def learn(
        self, text: str, actions: Sequence[Action], results: Sequence[ActionResult]
    ) -> bool:
        """Offer a successful AI-handled turn for learning. Returns True if a new reflex was saved."""

    def forget(self, text: str) -> bool: ...


@dataclass(slots=True)
class RouteContext:
    has_screen_reference: bool = False  # "this", "here", circled region, etc.
    recent_failures: int = 0
    conversation_turns: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class RouterEngine(Protocol):
    def route(self, text: str, ctx: RouteContext | None = None) -> RouteDecision: ...

    def escalate(self, decision: RouteDecision, reason: str) -> RouteDecision | None:
        """Next stronger route/model after a failure, or None if already at the top."""


# ---------------------------------------------------------------------------
# Safety
# ---------------------------------------------------------------------------


ConfirmFn = Callable[[Action, PolicyDecision], Awaitable[bool]]


@runtime_checkable
class GuardianEngine(Protocol):
    def authorize(self, action: Action) -> PolicyDecision:
        """Pure decision (no I/O besides reading rules). Fast: < 1 ms typical."""

    def record(
        self, action: Action, decision: PolicyDecision, result: ActionResult | None
    ) -> None:
        """Append to the audit log and the undo journal."""

    def last_undoable(self) -> Optional[tuple[Action, ActionResult]]: ...

    def panic(self) -> None:
        """Mark the system as stopped. Callers must check ``is_halted`` before acting."""

    @property
    def is_halted(self) -> bool: ...

    def resume(self) -> None: ...


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ToolCallRequest:
    id: str
    name: str  # canonical tool name, e.g. "windows.place"
    arguments: dict[str, Any]


@dataclass(slots=True)
class ChatMessage:
    role: str  # system | user | assistant | tool
    content: str
    name: str = ""
    tool_call_id: str = ""
    images: list[bytes] = field(default_factory=list)  # PNG bytes for vision
    tool_calls: list[ToolCallRequest] = field(
        default_factory=list
    )  # assistant turns that called tools


@dataclass(slots=True)
class ChatEvent:
    """Streamed from ``ModelHub.stream``."""

    kind: str  # "token" | "tool_call" | "done" | "error"
    text: str = ""
    tool_call: ToolCallRequest | None = None
    model: str = ""  # "provider:model" that actually answered
    usage: Mapping[str, Any] = field(
        default_factory=dict
    )  # tokens, cost_usd, ttft_ms, total_ms
    error: str = ""


@runtime_checkable
class ModelHub(Protocol):
    def stream(
        self,
        role: str,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[Mapping[str, Any]] = (),
        max_tokens: int = 1024,
        temperature: float = 0.3,
    ) -> AsyncIterator[ChatEvent]:
        """Stream a chat completion for a role with automatic fallback down the role's chain."""

    def current(self) -> Mapping[str, list[str]]:
        """role -> ordered fallback chain of "provider:model"."""


# ---------------------------------------------------------------------------
# Voice
# ---------------------------------------------------------------------------


TranscriptHandler = Callable[[Transcript], Awaitable[None] | None]


@runtime_checkable
class VoiceEngine(Protocol):
    async def start(self, on_transcript: TranscriptHandler) -> None: ...

    async def stop(self) -> None: ...

    async def speak(
        self, text: AsyncIterator[str] | str, *, interruptible: bool = True
    ) -> None:
        """Speak streamed text; returns when playback finishes or is interrupted."""

    async def interrupt(self) -> None:
        """Stop speaking now (barge-in / panic)."""

    @property
    def is_speaking(self) -> bool: ...


__all__ = [
    "AppIndex",
    "ChatEvent",
    "ChatMessage",
    "ConfirmFn",
    "GuardianEngine",
    "ModelHub",
    "ReflexEngine",
    "RouteContext",
    "RouterEngine",
    "ToolCallRequest",
    "TranscriptHandler",
    "VoiceEngine",
]

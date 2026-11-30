"""Scripted fake model for tests and ``fake=True`` hubs.

Each attempt on a ``provider:model`` (or any model of a provider) pops the next
script queued for it; a script is a list of steps with virtual-clock delays::

    fake = FakeModel(clock)
    fake.script("groq", [Fail("unavailable", status=503)])
    fake.script("google:gemini-2.5-flash",
                [Token("Hel", delay=0.2), Call("apps.open", {"name": "x"})])

With no script queued the fake echoes the last user message (in the same
words as the assistant's offline ``EchoModelHub``), so a fake hub is
usable end to end.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Sequence, Union

from kairo.assistant.interfaces import ToolCallRequest
from kairo.models.clock import Clock
from kairo.models.dialects.base import (
    CallSpec,
    Delta,
    Finish,
    TextDelta,
    ToolCallDone,
    ToolCallStarted,
    UsageDelta,
)
from kairo.models.errors import (
    ModelError,
    ProviderAuthError,
    ProviderRequestError,
    ProviderUnavailable,
    RateLimited,
    StreamProtocolError,
)


@dataclass(slots=True)
class Token:
    text: str
    delay: float = 0.0


@dataclass(slots=True)
class Call:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    id: str = ""
    delay: float = 0.0


@dataclass(slots=True)
class Fail:
    kind: str = "unavailable"  # unavailable|rate_limited|auth|bad_request|protocol
    status: int | None = None
    message: str = "scripted failure"
    retry_after: float | None = None
    delay: float = 0.0


@dataclass(slots=True)
class Stall:
    seconds: float


@dataclass(slots=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(slots=True)
class Cut:
    """End the stream without a finish marker (mid-stream disconnect)."""

    delay: float = 0.0


Step = Union[Token, Call, Fail, Stall, Usage, Cut]

_ERRORS: dict[str, type[ModelError]] = {
    "unavailable": ProviderUnavailable,
    "rate_limited": RateLimited,
    "auth": ProviderAuthError,
    "bad_request": ProviderRequestError,
    "protocol": StreamProtocolError,
}


class FakeModel:
    """Script registry shared by :class:`FakeBackend` instances."""

    def __init__(self, clock: Clock | None = None) -> None:
        self.clock = clock or Clock()
        self._scripts: dict[str, deque[list[Step]]] = defaultdict(deque)
        self.calls: list[CallSpec] = []

    def script(self, target: str, steps: Sequence[Step], *, times: int = 1) -> None:
        """Queue *steps* for the next *times* attempts on *target*
        (``"provider:model"`` or just ``"provider"``)."""
        for _ in range(times):
            self._scripts[target].append(list(steps))

    def pending(self, target: str) -> int:
        return len(self._scripts.get(target, ()))

    def _next(self, call: CallSpec) -> list[Step] | None:
        for key in (f"{call.provider.name}:{call.model}", call.provider.name):
            queue = self._scripts.get(key)
            if queue:
                return queue.popleft()
        return None

    @staticmethod
    def echo(call: CallSpec) -> list[Step]:
        last = next(
            (m.content for m in reversed(call.messages) if m.role == "user"), ""
        )
        # Same text as kairo.assistant's offline EchoModelHub.
        words = f"(fake {call.role or 'fast'} model) You said: {last}".split(" ")
        return [Token(w if i == 0 else f" {w}") for i, w in enumerate(words)]


class FakeBackend:
    """Backend that plays :class:`FakeModel` scripts instead of HTTP."""

    def __init__(self, model: FakeModel) -> None:
        self.model = model

    async def stream(self, call: CallSpec) -> AsyncIterator[Delta]:
        self.model.calls.append(call)
        steps = self.model._next(call) or FakeModel.echo(call)
        clock = self.model.clock
        calls = 0
        usage: Usage | None = None
        for step in steps:
            delay = getattr(step, "delay", 0.0)
            if isinstance(step, Stall):
                delay = step.seconds
            if delay:
                await clock.sleep(delay)
            if isinstance(step, Token):
                yield TextDelta(step.text)
            elif isinstance(step, Call):
                yield ToolCallStarted(calls)
                cid = step.id or f"call_fake{calls}"
                yield ToolCallDone(
                    ToolCallRequest(cid, step.name, dict(step.arguments))
                )
                calls += 1
            elif isinstance(step, Fail):
                raise _ERRORS[step.kind](
                    step.message, status=step.status, retry_after=step.retry_after
                )
            elif isinstance(step, Usage):
                usage = step
            elif isinstance(step, Cut):
                raise ProviderUnavailable(
                    "stream ended before the response was complete"
                )
        if usage is not None:
            yield UsageDelta(usage.input_tokens, usage.output_tokens)
        yield Finish("tool_calls" if calls else "stop")


__all__ = [
    "Call",
    "Cut",
    "Fail",
    "FakeBackend",
    "FakeModel",
    "Stall",
    "Step",
    "Token",
    "Usage",
]

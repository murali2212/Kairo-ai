"""The LLM tool-calling loop (Brain): stream, call tools, feed results back.

Each step streams one completion from ``ModelHub.stream(role, ...)``. Tokens
are published as ``brain.token`` and fed to the speech stream as they arrive.
Tool calls (which may arrive split across several events with the same id)
are merged, executed through the :class:`~kairo.assistant.executor.Executor`
(so Guardian sees every one) and their results are sent back to the model.
The loop ends when a step produces no tool calls, the step budget is spent,
or the owner barges in.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from kairo.assistant.bus import EventBus
from kairo.assistant.contracts import (
    Action,
    ActionResult,
    Origin,
    Topic,
    new_id,
    now_ms,
)
from kairo.assistant.executor import Executor
from kairo.assistant.interfaces import ChatMessage, ModelHub, ToolCallRequest
from kairo.assistant.observability import TurnTrace
from kairo.assistant.prompt import (
    SkillMatcher,
    build_messages,
    tool_call_message,
    tool_result_message,
)
from kairo.assistant.speech import Speaker, SpeechStream, raise_if_cancelling
from kairo.assistant.tools import ToolRegistry, schemas_for, tools_for_role

logger = logging.getLogger(__name__)

UNTRUSTED_OUTPUT_TOOLS = frozenset(
    {
        "web.search",
        "files.search",
        "clipboard.read",
        "screen.ocr",
        "screen.capture",
        "uia.find",
        "extend.inspect_repo",
        "shell.run",  # prints files, web pages, anything
        "windows.list",  # window titles come from web pages and documents
        "media.now_playing",  # track and channel names are set by third parties
    }
)
"""Tools whose output is external content: later actions in the turn are tainted."""

STEP_LIMIT_REPLY = "I ran out of steps before finishing that."


class LLMError(RuntimeError):
    """The model failed before producing any answer."""


@dataclass(slots=True)
class TurnState:
    """Mutable per-turn flags shared with the turn manager."""

    turn_id: str
    origin: Origin = Origin.TEXT
    speaker_verified: bool = False
    interrupted: bool = False
    heard: str | None = None
    tainted: bool = False
    speech: SpeechStream | None = None


@dataclass(slots=True)
class LLMResult:
    text: str = ""
    actions: list[Action] = field(default_factory=list)
    results: list[ActionResult] = field(default_factory=list)
    steps: int = 0
    hit_limit: bool = False
    interrupted: bool = False
    model: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


class _CallMerger:
    """Merges tool-call fragments that share an id, in first-seen order."""

    def __init__(self) -> None:
        self._order: list[str] = []
        self._names: dict[str, str] = {}
        self._args: dict[str, dict[str, Any]] = {}
        self._raw: dict[str, str] = {}

    def add(self, call: ToolCallRequest) -> None:
        cid = call.id or (self._order[-1] if self._order and not call.name else "")
        cid = cid or new_id("call_")
        if cid not in self._names:
            self._order.append(cid)
            self._names[cid] = ""
            self._args[cid] = {}
            self._raw[cid] = ""
        if call.name:
            self._names[cid] = call.name
        args: Any = call.arguments
        if isinstance(args, str):  # streamed JSON fragment
            self._raw[cid] += args
        elif isinstance(args, dict):
            self._args[cid].update(args)

    def calls(self) -> list[ToolCallRequest]:
        out = []
        for cid in self._order:
            args = dict(self._args[cid])
            raw = self._raw[cid].strip()
            if raw:
                try:
                    parsed = json.loads(raw)
                except ValueError:
                    parsed = {"__invalid_json__": raw}
                if isinstance(parsed, dict):
                    args.update(parsed)
            out.append(ToolCallRequest(cid, self._names[cid], args))
        return out


class BrainLoop:
    """Runs one LLM conversation turn with tools."""

    def __init__(
        self,
        *,
        hub: ModelHub,
        executor: Executor,
        registry: ToolRegistry,
        bus: EventBus,
        speaker: Speaker | None = None,
        skills: SkillMatcher | None = None,
        max_tokens: int = 1024,
    ) -> None:
        self.hub = hub
        self.executor = executor
        self.registry = registry
        self.bus = bus
        self.speaker = speaker
        self.skills = skills or SkillMatcher()
        self.max_tokens = max_tokens

    def tools_for(self, role: str) -> list[dict[str, Any]]:
        return schemas_for(tools_for_role(role, self.registry), self.registry)

    async def run(
        self,
        *,
        text: str,
        history: Sequence[ChatMessage],
        route: str,
        role: str,
        state: TurnState,
        max_steps: int,
        speak: bool = True,
        publish_tokens: bool = True,
        trace: TurnTrace | None = None,
        on_tool: Callable[[str], None] | None = None,
    ) -> LLMResult:
        result = LLMResult()
        messages = build_messages(
            route=route, text=text, history=history, skills=self.skills.snippet(text)
        )
        tools = self.tools_for(role)
        started = now_ms()
        for step in range(max_steps):
            result.steps = step + 1
            speech = self.speaker.stream() if (speak and self.speaker) else None
            state.speech = speech
            if speech is not None and trace is not None:
                speech.on_first_feed = lambda: trace.mark("first_speech")
            merger = _CallMerger()
            step_text: list[str] = []
            error = ""
            try:
                async for ev in self.hub.stream(
                    role, messages, tools=tools, max_tokens=self.max_tokens
                ):
                    raise_if_cancelling()
                    if state.interrupted:
                        break
                    if ev.kind == "token" and ev.text:
                        if trace is not None:
                            trace.mark("first_token")
                        step_text.append(ev.text)
                        if publish_tokens:
                            self.bus.publish(
                                Topic.TOKEN, {"text": ev.text, "turn_id": state.turn_id}
                            )
                        if speech is not None:
                            speech.feed(ev.text)
                    elif ev.kind == "tool_call" and ev.tool_call is not None:
                        merger.add(ev.tool_call)
                    elif ev.kind == "error":
                        error = ev.error or "model error"
                        break
                    elif ev.kind == "done":
                        result.model = ev.model or result.model
                        result.usage = dict(ev.usage)
                        break
            except asyncio.CancelledError:
                # Stop/supersede/panic: cut speech now; don't play out the buffer.
                if speech is not None:
                    speech.cancel()
                raise
            finally:
                if speech is not None:
                    speech.close()
            chunk = "".join(step_text)
            result.text += chunk
            if error and not result.text.strip() and not result.actions:
                if speech is not None:
                    speech.cancel()
                raise LLMError(error)
            calls = merger.calls()
            if state.interrupted:
                result.interrupted = True
                break
            if error or not calls:
                break
            if step == max_steps - 1:
                result.hit_limit = True
                break
            if speech is not None:
                await speech.wait()  # let this segment finish before tools speak
            if chunk:
                messages.append(ChatMessage("assistant", chunk))
            for call in calls:
                messages.append(tool_call_message(call))
                action_result = await self._run_tool(call, state, result, on_tool)
                messages.append(tool_result_message(call, action_result))
                if state.interrupted:
                    break
            if state.interrupted:
                result.interrupted = True
                break
        if trace is not None:
            trace.spans["llm"] = now_ms() - started
        if result.hit_limit:
            tail = (" " if result.text.strip() else "") + STEP_LIMIT_REPLY
            result.text += tail
            if speak and self.speaker is not None:
                state.speech = self.speaker.stream()
                state.speech.feed(tail)
                state.speech.close()
        return result

    async def _run_tool(
        self,
        call: ToolCallRequest,
        state: TurnState,
        result: LLMResult,
        on_tool: Callable[[str], None] | None,
    ) -> ActionResult:
        if on_tool is not None:
            on_tool(f"Running {call.name}")
        if "__invalid_json__" in call.arguments:
            return ActionResult(
                ok=False, message="Arguments were not valid JSON.", error="bad_args"
            )
        action = Action(
            tool=call.name,
            args=dict(call.arguments),
            origin=Origin.AGENT,
            tainted=state.tainted,
            speaker_verified=state.speaker_verified,
            request_id=state.turn_id,
        )
        out = await self.executor.execute(action)
        result.actions.append(action)
        result.results.append(out)
        if out.ok and (
            call.name in UNTRUSTED_OUTPUT_TOOLS or call.name.startswith("ext.")
        ):
            state.tainted = True
        return out


__all__ = [
    "BrainLoop",
    "LLMError",
    "LLMResult",
    "STEP_LIMIT_REPLY",
    "TurnState",
    "UNTRUSTED_OUTPUT_TOOLS",
]

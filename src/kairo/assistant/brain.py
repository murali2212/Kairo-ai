"""Turn manager: what happens to every final transcript (spec section 5).

Order for each FINAL transcript or ``assistant.send_text``:

1. A confirmation is pending -> interpret the reply as yes / no (unclear ->
   re-ask). Nothing else runs.
2. Halted after panic -> only "resume" is understood.
3. Reflex ``handle()`` -> run its actions and speak the reply. No LLM.
4. Router ``route()`` -> AGENT goes to the task board; anything else runs the
   LLM loop (with a spoken ack if the router expects > 1.5 s), streaming
   tokens to speech and ``brain.token``. One escalation on model failure.
5. A successful AI turn whose actions were all replayable is offered to
   ``reflex.learn()``.

A new turn supersedes (cancels) an in-flight conversational turn. Barge-in
stops generation and records only what was actually heard in the history.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from kairo.assistant.bus import EventBus
from kairo.assistant.confirm import ConfirmationBroker, ReplyStatus
from kairo.assistant.contracts import (
    TOOL_CATALOG,
    Action,
    ActionResult,
    Origin,
    Route,
    RouteDecision,
    Topic,
    Transcript,
    new_id,
)
from kairo.assistant.executor import Executor
from kairo.assistant.interfaces import (
    ChatMessage,
    GuardianEngine,
    ReflexEngine,
    RouteContext,
    RouterEngine,
)
from kairo.assistant.llm import BrainLoop, LLMError, LLMResult, TurnState
from kairo.assistant.observability import Tracer, TurnTrace, redact
from kairo.assistant.orb import OrbTracker
from kairo.assistant.phrases import Phrases, ack_category
from kairo.assistant.speech import Speaker, raise_if_cancelling
from kairo.assistant.tasks import TaskBoard
from kairo.assistant.yesno import Answer, interpret

logger = logging.getLogger(__name__)

_KEY_INTENTS = frozenset({"keys.request", "keys.leak_guard"})
"""Reflex intents raised when an utterance contained something key-like."""

_PANIC_WORDS = re.compile(
    r"^\s*(?:kairo[, ]*)?(panic|emergency stop|stop everything|stop all|"
    r"kill switch|freeze|halt)[.!]*\s*$",
    re.IGNORECASE,
)
_STOP_WORDS = re.compile(
    r"^\s*(?:kairo[, ]*)?(stop|stop it|cancel|cancel that|wait|never ?mind|"
    r"be quiet|quiet|shut up|that's enough)[.!]*\s*$",
    re.IGNORECASE,
)
_RESUME_WORDS = re.compile(
    r"\b(resume|unpause|start again|carry on|you can continue|wake up)\b", re.IGNORECASE
)


@dataclass(slots=True)
class BrainConfig:
    ack_threshold_ms: float = 1500.0
    max_steps: Mapping[str, int] = field(
        default_factory=lambda: {"easy": 3, "show": 5, "work": 8, "agent": 20}
    )
    history_turns: int = 10
    ack_text: str = "One moment."
    agent_ack_text: str = "On it."
    phrases: Phrases | None = None  # varied lines instead of the fixed ones


@dataclass(slots=True)
class TurnOutcome:
    turn_id: str
    handled_by: str  # reflex | llm | agent | confirm | control | error
    reply: str = ""
    route: str = ""
    actions: list[Action] = field(default_factory=list)
    results: list[ActionResult] = field(default_factory=list)
    interrupted: bool = False
    task_id: str = ""


class TurnManager:
    """Owns conversation state and runs turns."""

    def __init__(
        self,
        *,
        bus: EventBus,
        executor: Executor,
        broker: ConfirmationBroker,
        reflex: ReflexEngine,
        router: RouterEngine,
        guardian: GuardianEngine,
        loop: BrainLoop,
        speaker: Speaker,
        orb: OrbTracker,
        tasks: TaskBoard,
        tracer: Tracer | None = None,
        config: BrainConfig | None = None,
    ) -> None:
        self.bus = bus
        self.executor = executor
        self.broker = broker
        self.reflex = reflex
        self.router = router
        self.guardian = guardian
        self.loop = loop
        self.speaker = speaker
        self.orb = orb
        self.tasks = tasks
        self.tracer = tracer or Tracer()
        self.config = config or BrainConfig()
        self.history: list[ChatMessage] = []
        self.recent_failures = 0
        self._active: dict[str, tuple[asyncio.Task[Any], TurnState]] = {}
        executor.hooks.cancel = self.cancel_current
        bus.subscribe(Topic.BARGE_IN, self._on_barge_in, name="brain.barge_in")
        bus.subscribe(Topic.CONFIRM_REQUEST, self._on_confirm, name="brain.confirm")

    # ------------------------------------------------------------------ input
    async def on_transcript(self, transcript: Transcript) -> None:
        """``VoiceEngine.start`` callback."""
        payload = {"text": redact(transcript.text), "turn_id": transcript.turn_id}
        if not transcript.is_final:
            self.bus.publish(Topic.PARTIAL, payload)
            return
        self.bus.publish(Topic.FINAL, payload)
        self.submit(
            transcript.text,
            origin=Origin.VOICE,
            speaker_verified=transcript.speaker_verified,
            turn_id=transcript.turn_id,
        )

    def submit(
        self,
        text: str,
        *,
        origin: Origin = Origin.TEXT,
        speaker_verified: bool = False,
        turn_id: str | None = None,
    ) -> asyncio.Task[TurnOutcome]:
        """Handle a final utterance in the background; returns its task."""
        return asyncio.get_running_loop().create_task(
            self.handle(
                text, origin=origin, speaker_verified=speaker_verified, turn_id=turn_id
            )
        )

    async def handle(
        self,
        text: str,
        *,
        origin: Origin = Origin.TEXT,
        speaker_verified: bool = False,
        turn_id: str | None = None,
    ) -> TurnOutcome:
        """Handle one final utterance and return what happened."""
        turn_id = turn_id or new_id("turn_")
        text = text.strip()
        if not text:
            return TurnOutcome(turn_id, "control")
        if _PANIC_WORDS.match(text):
            # Checked before everything else: no taught shortcut and no pending
            # confirmation can swallow it.
            await self.panic()
            reply = "Stopped everything. Say resume when you want me back."
            await self._answer(turn_id, reply)
            return TurnOutcome(turn_id, "control", reply)
        if self.broker.pending is not None:
            return await self._confirm_reply(text, origin, speaker_verified, turn_id)
        if self._halted():
            return await self._while_halted(text, turn_id)
        for other in list(self._active.values()):  # supersede in-flight turns
            other[0].cancel()
        state = TurnState(turn_id, origin=origin, speaker_verified=speaker_verified)
        task = asyncio.current_task()
        assert task is not None
        self._active[turn_id] = (task, state)
        trace = self.tracer.begin(redact(text), turn_id)
        self.orb.turn_started()
        ok = True
        try:
            outcome = await self._run_turn(text, state, trace)
            raise_if_cancelling()  # a stop/supersede must win even if swallowed
            return outcome
        except asyncio.CancelledError:
            ok = False
            raise
        except Exception:
            ok = False
            logger.exception("turn %s failed", turn_id)
            self.orb.error()
            reply = "Sorry, something went wrong."
            await self._answer(turn_id, reply)
            return TurnOutcome(turn_id, "error", reply)
        finally:
            self._active.pop(turn_id, None)
            self.orb.turn_finished()
            self.tracer.end(trace, ok=ok)

    # ------------------------------------------------------------------ turns
    async def _run_turn(
        self, text: str, state: TurnState, trace: TurnTrace
    ) -> TurnOutcome:
        # Reflex sees the raw words (its secret guard needs them); everything
        # after it (router, models, history, traces) only gets a redacted copy.
        spoken, text = text, redact(text)
        with trace.span("reflex"):
            try:
                reflex = self.reflex.handle(spoken, origin=state.origin)
            except Exception:
                logger.exception("reflex.handle failed")
                reflex = None
        if reflex is not None and reflex.handled:
            trace.route = Route.INSTANT.value
            if reflex.intent is not None and reflex.intent.name in _KEY_INTENTS:
                # Reflex refused something key-shaped (even one the redaction
                # patterns do not know): keep it out of the history entirely.
                text = "[a secret key was pasted here]"
                trace.text = text
            return await self._run_reflex(
                text, state, trace, reflex.actions, reflex.reply, reflex.replay_key
            )
        if _STOP_WORDS.match(text):
            trace.route = "control"
            return await self._run_reflex(
                text, state, trace, [Action("assistant.cancel")], ""
            )

        with trace.span("route"):
            ctx = RouteContext(
                recent_failures=self.recent_failures,
                conversation_turns=len(self.history) // 2,
            )
            try:
                decision = self.router.route(text, ctx)
            except Exception:
                logger.exception("router.route failed")
                decision = RouteDecision(Route.EASY, "fast", "router error", 0.0)
        if decision.route == Route.INSTANT:
            decision = RouteDecision(
                Route.EASY, decision.model_role or "fast", "instant"
            )
        trace.route = decision.route.value
        self.bus.publish(
            Topic.ROUTED,
            {
                "turn_id": state.turn_id,
                "route": decision.route.value,
                "model_role": decision.model_role,
                "reason": decision.reason,
            },
        )
        if decision.route == Route.AGENT:
            return await self._start_agent(text, state, decision)
        if decision.expected_ms > self.config.ack_threshold_ms:
            trace.mark("ack")
            ack = self.config.ack_text
            if self.config.phrases is not None:
                category = ack_category(text, decision.model_role)
                ack = self.config.phrases.pick(category)
            self.speaker.say_soon(ack)
        return await self._run_llm(text, state, trace, decision)

    async def _run_reflex(
        self,
        text: str,
        state: TurnState,
        trace: TurnTrace,
        actions: list[Action],
        reply: str,
        replay_key: str = "",
    ) -> TurnOutcome:
        for action in actions:
            # Learned replays keep Origin.REPLAY so Guardian applies replay rules.
            if action.origin != Origin.REPLAY:
                action.origin = state.origin
            action.speaker_verified = state.speaker_verified
            action.request_id = state.turn_id
        with trace.span("execute"):
            results = await self.executor.execute_many(actions) if actions else []
        failed = next((r for r in results if not r.ok), None)
        if replay_key and (
            failed is not None or any(r.verified is False for r in results)
        ):
            # A learned replay that no longer works must not be replayed again.
            invalidate = getattr(self.reflex, "invalidate", None)
            if invalidate is not None:
                try:
                    invalidate(replay_key)
                except Exception:
                    logger.exception("reflex.invalidate failed")
        if failed is not None:
            self.orb.error()
            reply = failed.message or "That didn't work."
        elif not reply:
            reply = " ".join(r.message for r in results if r.message)
        trace.mark("actions_done")
        await self._answer(state.turn_id, reply, state)
        self._remember(text, reply, state)
        return TurnOutcome(
            state.turn_id,
            "reflex",
            reply,
            Route.INSTANT.value,
            list(actions),
            results,
            state.interrupted,
        )

    async def _run_llm(
        self, text: str, state: TurnState, trace: TurnTrace, decision: RouteDecision
    ) -> TurnOutcome:
        route = decision.route.value
        steps = self.config.max_steps.get(route, 3)
        history = list(self.history)
        try:
            result = await self.loop.run(
                text=text,
                history=history,
                route=route,
                role=decision.model_role,
                state=state,
                max_steps=steps,
                trace=trace,
            )
        except LLMError as exc:
            self.recent_failures += 1
            escalated = self._escalate(decision, str(exc))
            if escalated is None:
                return await self._llm_failed(state, str(exc))
            self.bus.publish(
                Topic.ROUTED,
                {
                    "turn_id": state.turn_id,
                    "route": escalated.route.value,
                    "model_role": escalated.model_role,
                    "reason": escalated.reason,
                },
            )
            try:
                result = await self.loop.run(
                    text=text,
                    history=history,
                    route=escalated.route.value,
                    role=escalated.model_role,
                    state=state,
                    max_steps=self.config.max_steps.get(escalated.route.value, steps),
                    trace=trace,
                )
            except LLMError as exc2:
                return await self._llm_failed(state, str(exc2))
        if state.speech is not None:
            await state.speech.wait()
        reply = result.text.strip()
        if not state.interrupted:
            self.bus.publish(Topic.ANSWER, {"text": reply, "turn_id": state.turn_id})
            self._maybe_learn(text, result)
        if result.results and not all(r.ok for r in result.results):
            self.recent_failures += 1
        else:
            self.recent_failures = 0
        self._remember(text, reply, state)
        return TurnOutcome(
            state.turn_id,
            "llm",
            reply,
            route,
            result.actions,
            result.results,
            state.interrupted or result.interrupted,
        )

    def _escalate(self, decision: RouteDecision, reason: str) -> RouteDecision | None:
        try:
            return self.router.escalate(decision, reason)
        except Exception:
            logger.exception("router.escalate failed")
            return None

    async def _llm_failed(self, state: TurnState, error: str) -> TurnOutcome:
        logger.warning("model failed for %s: %s", state.turn_id, error)
        self.orb.error()
        reply = "I can't reach a model right now."
        await self._answer(state.turn_id, reply, state)
        return TurnOutcome(state.turn_id, "error", reply)

    def _maybe_learn(self, text: str, result: LLMResult) -> None:
        if not result.actions or result.hit_limit or result.interrupted:
            return
        for action, res in zip(result.actions, result.results):
            spec = TOOL_CATALOG.get(action.tool)
            if not res.ok or spec is None or not spec.replayable or action.tainted:
                return
        try:
            self.reflex.learn(text, result.actions, result.results)
        except Exception:
            logger.exception("reflex.learn failed")

    async def _start_agent(
        self, text: str, state: TurnState, decision: RouteDecision
    ) -> TurnOutcome:
        history = list(self.history)
        steps = self.config.max_steps.get("agent", 20)
        bg_state = TurnState(
            new_id("turn_"),
            origin=state.origin,
            speaker_verified=state.speaker_verified,
        )

        async def body(task, progress):  # type: ignore[no-untyped-def]
            result = await self.loop.run(
                text=text,
                history=history,
                route=Route.AGENT.value,
                role=decision.model_role or "smart",
                state=bg_state,
                max_steps=steps,
                speak=False,
                publish_tokens=False,
                on_tool=progress,
            )
            return result.text.strip() or "Finished."

        task = self.tasks.submit(_title(text), body)
        reply = self.config.agent_ack_text
        if self.config.phrases is not None:
            reply = self.config.phrases.pick("long_task")
        await self._answer(state.turn_id, reply, state)
        self._remember(text, reply, state)
        return TurnOutcome(
            state.turn_id, "agent", reply, Route.AGENT.value, task_id=task.id
        )

    # ------------------------------------------------------------ confirmations
    async def _confirm_reply(
        self, text: str, origin: Origin, verified: bool, turn_id: str
    ) -> TurnOutcome:
        pending = self.broker.pending
        assert pending is not None
        answer = interpret(text)
        if answer is Answer.UNCLEAR:
            reply = f"Sorry, was that a yes or a no? {pending.prompt}"
        else:
            status = self.broker.respond_reply(
                answer is Answer.YES,
                origin=origin,
                speaker_verified=verified,
                confirm_id=pending.id,
            )
            if status is ReplyStatus.ACCEPTED:
                return TurnOutcome(turn_id, "confirm", answer.value)
            reply = "I need to hear that from you, or you can click Approve."
        await self.speaker.say(reply)
        return TurnOutcome(turn_id, "confirm", reply)

    async def _on_confirm(self, topic: str, payload: Mapping[str, Any]) -> None:
        prompt = str(payload.get("prompt", ""))
        if prompt:
            await self.speaker.say(prompt)

    # ------------------------------------------------------------ control
    def _halted(self) -> bool:
        try:
            return bool(self.guardian.is_halted)
        except Exception:
            return True

    async def resume(self) -> None:
        """Clear a panic halt."""
        try:
            self.guardian.resume()
        except Exception:
            logger.exception("guardian.resume failed")

    async def _while_halted(self, text: str, turn_id: str) -> TurnOutcome:
        if _RESUME_WORDS.search(text):
            await self.resume()
            reply = "I'm back."
        else:
            reply = "I'm stopped. Say 'resume' when you want me back."
        await self._answer(turn_id, reply)
        return TurnOutcome(turn_id, "control", reply)

    async def cancel_current(self) -> None:
        """``assistant.cancel``: stop other turns' work, speech and confirmations."""
        me = asyncio.current_task()
        for task, _state in list(self._active.values()):
            if task is not me:
                task.cancel()
        self.broker.cancel_all()
        await self.speaker.interrupt()

    async def panic(self) -> None:
        """Stop everything now (spec 6.10 panic key)."""
        try:
            self.guardian.panic()
        except Exception:
            logger.exception("guardian.panic failed")
        self.broker.cancel_all()
        me = asyncio.current_task()
        turns = [t for t, _ in self._active.values() if t is not me]
        for task in turns:
            task.cancel()
        await self.speaker.interrupt()
        await self.tasks.cancel_all()
        if turns:
            await asyncio.gather(*turns, return_exceptions=True)
        self.orb.reset()
        self.bus.publish(Topic.PANIC, {})

    def _on_barge_in(self, topic: str, payload: Mapping[str, Any]) -> None:
        heard = payload.get("heard")
        if not isinstance(heard, str):
            voice_heard = getattr(self.speaker.voice, "heard_text", None)
            heard = voice_heard if isinstance(voice_heard, str) else None
        for _task, state in self._active.values():
            if state.speech is not None or state.origin == Origin.VOICE:
                state.interrupted = True
                if heard is not None:
                    state.heard = heard

    # ------------------------------------------------------------ helpers
    async def _answer(
        self, turn_id: str, reply: str, state: TurnState | None = None
    ) -> None:
        if not reply:
            return
        self.bus.publish(Topic.ANSWER, {"text": reply, "turn_id": turn_id})
        if state is None or not state.interrupted:
            await self.speaker.say(reply)

    def _remember(self, text: str, reply: str, state: TurnState) -> None:
        if state.interrupted:
            heard = state.heard
            if heard is None:
                heard = state.speech.fed if state.speech is not None else reply
            reply = f"{heard.strip()} [interrupted]".strip()
        self.history.append(ChatMessage("user", text))
        self.history.append(ChatMessage("assistant", reply))
        limit = max(1, self.config.history_turns) * 2
        if len(self.history) > limit:
            del self.history[: len(self.history) - limit]

    @property
    def active_turns(self) -> int:
        return len(self._active)


def _title(text: str, limit: int = 48) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text[:1].upper() + text[1:]
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut[:1].upper() + cut[1:] + "…"


__all__ = ["BrainConfig", "TurnManager", "TurnOutcome"]

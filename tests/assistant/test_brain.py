"""End-to-end turns through the real bus, executor, brain loop and speaker."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from kairo.assistant.contracts import (
    Action,
    ActionResult,
    Decision,
    Origin,
    ReflexResult,
    Route,
    RouteDecision,
    Topic,
    Transcript,
)
from kairo.assistant.daemon import AssistantConfig, build_kairo
from kairo.assistant.interfaces import ChatEvent, ToolCallRequest
from kairo.assistant.llm import STEP_LIMIT_REPLY
from kairo.assistant.prompt import SkillMatcher

from ._fakes import (
    FakeGuardian,
    FakeProvider,
    FakeReflex,
    FakeRouter,
    FakeVoice,
    ScriptedHub,
    tok,
)

pytestmark = pytest.mark.asyncio

TOOLS = [
    "apps.open",
    "media.play",
    "files.delete",
    "web.search",
    "system.volume",
    "windows.place",
    "answer.math",
]


def stack(
    *,
    reflex: FakeReflex | None = None,
    router: FakeRouter | None = None,
    hub: ScriptedHub | None = None,
    guardian: FakeGuardian | None = None,
    provider: FakeProvider | None = None,
    voice: FakeVoice | None = None,
    skills: SkillMatcher | None = None,
    **cfg: Any,
):  # type: ignore[no-untyped-def]
    k = build_kairo(
        fake=True,
        config=AssistantConfig(ipc=False, **cfg),
        reflex=reflex or FakeReflex(),
        router=router or FakeRouter(),
        hub=hub or ScriptedHub([]),
        guardian=guardian or FakeGuardian(),
        voice=voice or FakeVoice(),
        providers=[provider or FakeProvider(TOOLS)],
        skills=skills or SkillMatcher(lambda q, k: []),
        load_subsystems=False,
    )
    events: list[tuple[str, dict]] = []
    k.bus.subscribe("*", lambda t, p: events.append((t, dict(p))))
    return k, events


async def started(k):  # type: ignore[no-untyped-def]
    await k.start()
    return k


async def wait_for(pred, timeout: float = 2.0) -> None:  # type: ignore[no-untyped-def]
    deadline = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met")
        await asyncio.sleep(0.002)


OPEN_SPOTIFY = ReflexResult(
    handled=True,
    actions=[Action("apps.open", {"name": "Spotify"})],
    reply="Opening Spotify.",
)


async def test_open_spotify_via_reflex_speaks_reply() -> None:
    reflex = FakeReflex({"open spotify": OPEN_SPOTIFY})
    hub = ScriptedHub([])
    k, events = stack(reflex=reflex, hub=hub)
    await started(k)
    out = await k.ask("Open Spotify", origin=Origin.VOICE)
    await k.bus.drain()
    assert out.handled_by == "reflex" and out.reply == "Opening Spotify."
    assert out.results[0].ok
    prov = k.registry.provider_for("apps.open")
    assert prov.calls[0].args == {"name": "Spotify"}
    assert prov.calls[0].origin is Origin.VOICE
    assert k.voice.spoken == ["Opening Spotify."]
    assert hub.calls == []  # no LLM
    topics = [t for t, _ in events]
    assert "action.start" in topics and "action.end" in topics
    assert (
        "brain.answer",
        {"text": "Opening Spotify.", "turn_id": out.turn_id},
    ) in events
    assert "ui.open_dashboard" not in topics
    states = [p["state"] for t, p in events if t == "ui.orb_state"]
    assert states[0] == "thinking" and states[-1] == "idle" and "speaking" in states
    await k.stop()


async def test_reflex_failure_message_and_multi_action_order() -> None:
    prov = FakeProvider(
        TOOLS,
        behaviour={
            "media.play": lambda a: ActionResult(
                ok=False, message="Spotify isn't signed in."
            )
        },
    )
    reflex = FakeReflex(
        {
            "play x": ReflexResult(
                handled=True,
                actions=[
                    Action("apps.open", {"name": "Spotify"}),
                    Action("media.play", {"query": "x"}),
                ],
                reply="Playing x.",
            ),
            "thanks": ReflexResult(handled=True, reply="Any time."),
        }
    )
    k, events = stack(reflex=reflex, provider=prov)
    await started(k)
    out = await k.ask("play x")
    assert out.reply == "Spotify isn't signed in."
    assert [c.tool for c in prov.calls] == ["apps.open", "media.play"]
    assert (await k.ask("thanks")).reply == "Any time."
    await k.stop()


async def test_confirmation_flow_spoken_yes_verified_and_unverified() -> None:
    reflex = FakeReflex(
        {
            "delete it": ReflexResult(
                handled=True,
                actions=[Action("files.delete", {"paths": ["a.txt"]})],
                reply="Deleted.",
            )
        }
    )
    k, events = stack(reflex=reflex)
    await started(k)
    turn = k.turns.submit("delete it", origin=Origin.VOICE, speaker_verified=False)
    await wait_for(lambda: k.broker.pending is not None)
    assert k.orb.state.value == "needs_you"
    # stranger says yes: rejected, still pending
    r1 = await k.turns.handle("yes", origin=Origin.VOICE, speaker_verified=False)
    assert "hear that from you" in r1.reply and k.broker.pending is not None
    # unclear: re-ask
    r2 = await k.turns.handle("what?", origin=Origin.VOICE, speaker_verified=True)
    assert r2.reply.startswith("Sorry, was that a yes or a no?")
    # owner says yes
    r3 = await k.turns.handle(
        "yes go ahead", origin=Origin.VOICE, speaker_verified=True
    )
    assert r3.handled_by == "confirm"
    out = await turn
    assert out.reply == "Deleted." and out.results[0].ok
    await k.bus.drain()
    prompts = [s for s in k.voice.spoken if s.startswith("Should I")]
    assert prompts, k.voice.spoken
    await k.stop()


async def test_confirmation_click_deny_and_timeout() -> None:
    reflex = FakeReflex(
        {
            "delete it": ReflexResult(
                handled=True, actions=[Action("files.delete", {"paths": ["a"]})]
            )
        }
    )
    k, events = stack(reflex=reflex, confirm_timeout_s=0.1)
    await started(k)
    turn = k.turns.submit("delete it")
    await wait_for(lambda: k.broker.pending is not None)
    assert k.confirm_respond(k.broker.pending.id, True)
    assert (await turn).results[0].ok
    turn = k.turns.submit("delete it")
    await wait_for(lambda: k.broker.pending is not None)
    k.confirm_respond(k.broker.pending.id, False)
    assert (await turn).reply == "Okay, I won't."
    out = await k.ask("delete it")
    assert out.reply == "No answer, so I didn't do it."
    prov = k.registry.provider_for("files.delete")
    assert len(prov.calls) == 1
    await k.stop()


async def test_block_is_spoken_and_published() -> None:
    reflex = FakeReflex(
        {
            "open x": ReflexResult(
                handled=True, actions=[Action("apps.open", {"name": "x"})]
            )
        }
    )
    k, events = stack(
        reflex=reflex, guardian=FakeGuardian({"apps.open": Decision.BLOCK})
    )
    await started(k)
    out = await k.ask("open x")
    await k.bus.drain()
    assert out.reply == "I can't do that: block by test."
    assert (
        "guardian.blocked",
        {"tool": "apps.open", "reason": "block by test"},
    ) in events
    assert k.voice.spoken[-1] == out.reply
    await k.stop()


async def test_llm_tool_loop_split_call_error_feedback_and_streaming() -> None:
    def fail_search(a):  # type: ignore[no-untyped-def]
        return ActionResult(ok=False, message="Search is offline.", error="offline")

    prov = FakeProvider(TOOLS, behaviour={"web.search": fail_search})
    hub = ScriptedHub(
        [
            [
                tok("Let me "),
                tok("check. "),
                ChatEvent(
                    "tool_call",
                    tool_call=ToolCallRequest("c1", "windows.place", {"app": "chrome"}),
                ),
                ChatEvent(
                    "tool_call",
                    tool_call=ToolCallRequest("c1", "", {"position": "left"}),
                ),
                ChatEvent(
                    "tool_call",
                    tool_call=ToolCallRequest("c2", "web.search", '{"query": '),
                ),  # type: ignore[arg-type]
                ChatEvent(
                    "tool_call", tool_call=ToolCallRequest("c2", "", '"weather"}')
                ),  # type: ignore[arg-type]
                ChatEvent("done", model="fake:fast"),
            ],
            [
                tok("Chrome is on the left, "),
                tok("but search is down."),
                ChatEvent("done"),
            ],
        ]
    )
    k, events = stack(hub=hub, provider=prov)
    await started(k)
    out = await k.ask("put chrome left and check the weather")
    await k.bus.drain()
    assert out.handled_by == "llm"
    assert out.reply == "Let me check. Chrome is on the left, but search is down."
    place = next(c for c in prov.calls if c.tool == "windows.place")
    assert place.args == {"app": "chrome", "position": "left"}
    assert place.origin is Origin.AGENT
    search = next(c for c in prov.calls if c.tool == "web.search")
    assert search.args == {"query": "weather"}
    # second model call saw both tool results, including the error
    _, messages, tools = hub.calls[1]
    tool_msgs = [m for m in messages if m.role == "tool"]
    assert [m.tool_call_id for m in tool_msgs] == ["c1", "c2"]
    assert '"error": "offline"' in tool_msgs[1].content
    assert {t["name"] for t in tools} >= {"windows.place", "web.search"}
    # tokens streamed to the bus and spoken in two segments
    tokens = [p["text"] for t, p in events if t == "brain.token"]
    assert "".join(tokens) == out.reply
    assert k.voice.spoken == [
        "Let me check.",
        "Chrome is on the left, but search is down.",
    ]
    assert k.voice.chunks[0] == ["Let me ", "check. "]
    # mixed results -> nothing learned
    assert k.reflex.learned == []
    assert "ui.open_dashboard" not in [t for t, _ in events]
    await k.stop()


async def test_llm_max_steps_and_learning_on_replayable_success() -> None:
    call = lambda i: ChatEvent(  # noqa: E731
        "tool_call", tool_call=ToolCallRequest(f"c{i}", "system.volume", {"level": 10})
    )
    hub = ScriptedHub([[call(i), ChatEvent("done")] for i in range(5)])
    k, _ = stack(hub=hub, max_steps={"easy": 2})
    await started(k)
    out = await k.ask("volume ten")
    assert out.reply == STEP_LIMIT_REPLY
    assert len(hub.calls) == 2 and len(out.actions) == 1
    assert k.reflex.learned == []  # hit the limit: not learned

    hub2 = ScriptedHub(
        [[call(9), ChatEvent("done")], [tok("Done."), ChatEvent("done")]]
    )
    k2, _ = stack(hub=hub2)
    await started(k2)
    await k2.ask("set volume to ten")
    assert len(k2.reflex.learned) == 1
    text, actions, results = k2.reflex.learned[0]
    assert text == "set volume to ten" and actions[0].tool == "system.volume"
    await k.stop()
    await k2.stop()


async def test_llm_error_escalates_then_gives_up() -> None:
    hub = ScriptedHub(
        [[ChatEvent("error", error="rate limited")], [tok("Hi."), ChatEvent("done")]]
    )
    router = FakeRouter()
    k, events = stack(hub=hub, router=router)
    await started(k)
    out = await k.ask("hello")
    assert out.reply == "Hi." and router.escalations == 1
    assert [c[0] for c in hub.calls] == ["fast", "smart"]
    hub.scripts = [[ChatEvent("error", error="x")], [ChatEvent("error", error="y")]]
    out = await k.ask("hello again")
    assert out.handled_by == "error" and out.reply == "I can't reach a model right now."
    await k.stop()


async def test_ack_for_slow_routes_and_skills_injected() -> None:
    hub = ScriptedHub([[tok("Here."), ChatEvent("done")]])
    router = FakeRouter(RouteDecision(Route.WORK, "smart", "t", 2500.0))
    skills = SkillMatcher(
        lambda q, k: [{"name": "excel", "instructions": "Use pivot tables."}]
    )
    k, _ = stack(hub=hub, router=router, skills=skills)
    await started(k)
    await k.ask("analyse my sheet")
    assert k.voice.spoken[0] == "One moment."
    system = [m.content for m in hub.calls[0][1] if m.role == "system"]
    assert "Murali" in system[0]
    assert any("excel: Use pivot tables." in s for s in system)
    await k.stop()


async def test_barge_in_trims_history_to_heard_text() -> None:
    voice = FakeVoice(chunk_delay=0.02)
    hub = ScriptedHub(
        [
            [tok(w + " ") for w in "one two three four five six seven".split()]
            + [ChatEvent("done")]
        ],
        delay=0.005,
    )
    k, events = stack(hub=hub, voice=voice)
    await started(k)
    turn = k.turns.submit("count", origin=Origin.VOICE)
    await wait_for(lambda: len(voice.chunks) or voice.is_speaking)
    await asyncio.sleep(0.03)
    await voice.interrupt()
    k.bus.publish(Topic.BARGE_IN, {"heard": "one two"})
    out = await turn
    assert out.interrupted
    assert k.turns.history[-1].content == "one two [interrupted]"
    assert k.turns.history[-2].content == "count"
    assert not any(t == "brain.answer" for t, _ in events)
    await k.stop()


async def test_new_turn_supersedes_old_and_stop_words_cancel() -> None:
    hub = ScriptedHub([[tok("a")] * 200 + [ChatEvent("done")]], delay=0.01)
    k, _ = stack(hub=hub)
    await started(k)
    first = k.turns.submit("talk forever")
    await wait_for(lambda: k.turns.active_turns == 1)
    await asyncio.sleep(0.02)
    out = await k.ask("stop")
    assert out.reply == "Stopped."
    with pytest.raises(asyncio.CancelledError):
        await first
    assert k.turns.active_turns == 0
    await k.stop()


async def test_agent_task_lifecycle_and_announcement() -> None:
    hub = ScriptedHub(
        [
            [
                ChatEvent(
                    "tool_call",
                    tool_call=ToolCallRequest("c1", "web.search", {"query": "pdf"}),
                ),
                ChatEvent("done"),
            ],
            [tok("Your summary is ready. Three points."), ChatEvent("done")],
        ]
    )
    router = FakeRouter(RouteDecision(Route.AGENT, "smart", "t", 5000.0))
    k, events = stack(hub=hub, router=router)
    await started(k)
    out = await k.ask("summarize the pdf on my desktop")
    assert out.handled_by == "agent" and out.reply == "On it."
    task = await k.tasks.wait(out.task_id, timeout=2)
    await k.bus.drain()
    assert task.status.value == "done" and task.steps == ["Running web.search"]
    statuses = [p["status"] for t, p in events if t == "tasks.update"]
    assert statuses[0] == "queued" and statuses[-1] == "done" and "running" in statuses
    assert (
        k.voice.spoken[-1]
        == "Summarize the pdf on my desktop is done. Your summary is ready."
    )
    assert not [
        t for t, _ in events if t == "brain.token"
    ]  # background: no token stream
    await k.stop()


async def test_panic_cancels_agent_task_and_speech() -> None:
    gate = asyncio.Event()

    async def slow(a):  # type: ignore[no-untyped-def]
        await gate.wait()
        return ActionResult(ok=True)

    prov = FakeProvider(TOOLS, behaviour={"web.search": slow})
    hub = ScriptedHub(
        [
            [
                ChatEvent(
                    "tool_call",
                    tool_call=ToolCallRequest("c1", "web.search", {"query": "x"}),
                ),
                ChatEvent("done"),
            ]
        ]
    )
    router = FakeRouter(RouteDecision(Route.AGENT, "smart", "t", 5000.0))
    k, events = stack(hub=hub, router=router, provider=prov)
    await started(k)
    out = await k.ask("research laptops for an hour")
    await wait_for(lambda: prov.calls)
    await k.panic()
    await k.bus.drain()
    task = k.tasks.get(out.task_id)
    assert task.status.value == "failed" and task.detail == "Cancelled"
    assert k.voice.interrupts >= 1
    assert ("guardian.panic", {}) in events
    assert k.guardian.is_halted and k.orb.state.value == "idle"
    # halted: actions refused until resume
    refused = await k.ask("open spotify")
    assert "resume" in refused.reply
    back = await k.ask("resume")
    assert back.reply == "I'm back." and not k.guardian.is_halted
    await k.stop()


async def test_undo_through_brain() -> None:
    reflex = FakeReflex(
        {
            "volume 10": ReflexResult(
                handled=True, actions=[Action("system.volume", {"level": 10})]
            ),
            "undo that": ReflexResult(handled=True, actions=[Action("assistant.undo")]),
        }
    )
    k, _ = stack(reflex=reflex)
    await started(k)
    await k.ask("volume 10")
    out = await k.ask("undo that")
    assert out.reply == "Reverted system.volume."
    prov = k.registry.provider_for("system.volume")
    assert prov.calls[-1].args == {"_undo": {"args": {"level": 10}}}
    await k.stop()


async def test_transcripts_partial_and_final_and_dashboard_only_on_request() -> None:
    reflex = FakeReflex(
        {
            "open spotify": OPEN_SPOTIFY,
            "open dashboard": ReflexResult(
                handled=True, actions=[Action("ui.open_dashboard")]
            ),
        }
    )
    k, events = stack(reflex=reflex)
    await started(k)
    await k.turns.on_transcript(Transcript("open spo", is_final=False))
    await k.turns.on_transcript(
        Transcript("open spotify", is_final=True, speaker_verified=True)
    )
    await wait_for(lambda: k.voice.spoken)
    await k.bus.drain()
    topics = [t for t, _ in events]
    assert "voice.partial" in topics and "voice.final" in topics
    assert "ui.open_dashboard" not in topics
    out = await k.ask("open dashboard")
    await k.bus.drain()
    assert out.reply == "Opening the dashboard."
    assert [t for t, _ in events].count("ui.open_dashboard") == 1
    assert (await k.ask("   ")).handled_by == "control"
    await k.stop()


async def test_reflex_path_latency_budget() -> None:
    """Bus + executor + brain overhead on the reflex path: p95 < 10 ms."""
    reflex = FakeReflex({"open spotify": OPEN_SPOTIFY})
    k, _ = stack(reflex=reflex)
    await started(k)
    samples = []
    loop = asyncio.get_running_loop()
    for _ in range(200):
        t0 = loop.time()
        out = await k.ask("open spotify")
        samples.append((loop.time() - t0) * 1000)
        assert out.results[0].ok
    samples.sort()
    p95 = samples[int(0.95 * (len(samples) - 1))]
    assert p95 < 10.0, f"p95={p95:.2f}ms"
    report = k.tracer.latency_report()
    assert report["execute"]["p95"] < 10.0
    await k.stop()


class SwallowingVoice(FakeVoice):
    """A voice engine that treats cancellation as 'interrupted' and returns normally.

    Real engines commonly do this; it made asyncio drop the turn's cancel
    (the parent task resumes as if nothing happened), which surfaced on Windows.
    """

    def __init__(self, *, long_replies: bool = True) -> None:
        super().__init__()
        self.swallowed = 0
        self.long_replies = long_replies  # complete sentences "play" until stopped

    async def speak(self, text, *, interruptible: bool = True) -> None:  # type: ignore[no-untyped-def]
        self._speaking = True
        self._stop = asyncio.Event()
        try:
            if not isinstance(text, str):
                async for _chunk in text:
                    if self._stop.is_set():
                        break
            elif not self.long_replies:
                self.spoken.append(text)
                return
            await asyncio.wait_for(self._stop.wait(), 30)  # ends on interrupt()
        except asyncio.CancelledError:
            self.swallowed += 1  # swallow, like an interrupted engine
        finally:
            self._speaking = False


async def test_cancel_wins_even_when_voice_swallows_cancellation() -> None:
    voice = SwallowingVoice()
    k, _ = stack(
        reflex=FakeReflex({"hi": ReflexResult(handled=True, reply="Hello!")}),
        voice=voice,
    )
    await started(k)
    task = k.turns.submit("hi")
    await wait_for(lambda: voice.is_speaking)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert voice.swallowed == 1
    assert k.turns.active_turns == 0
    await k.stop()


async def test_stop_cancels_streaming_answer_when_voice_swallows() -> None:
    hub = ScriptedHub([[tok("word ")] * 500 + [ChatEvent("done")]], delay=0.005)
    voice = SwallowingVoice(long_replies=False)
    k, _ = stack(hub=hub, voice=voice)
    await started(k)
    first = k.turns.submit("talk forever")
    await wait_for(lambda: voice.is_speaking)
    out = await k.ask("stop")
    assert out.reply == "Stopped."
    with pytest.raises(asyncio.CancelledError):
        await first
    assert k.turns.active_turns == 0
    assert voice.swallowed >= 1  # its speech was cut, not played out
    await k.stop()

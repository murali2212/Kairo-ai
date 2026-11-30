"""VoiceEngine contract: core wiring, interrupt, fallback, clips."""

from __future__ import annotations

import asyncio

import pytest

from kairo.assistant.contracts import Topic
from kairo.assistant.interfaces import VoiceEngine
from kairo.voice import build_voice
from kairo.voice.clock import JumpClock
from kairo.voice.profiles import VoiceProfile
from kairo.voice.stt.fake import FakeSTT
from kairo.voice.tts.fake import FakeTTS

from .sim import Bus


def test_build_voice_fake_satisfies_protocol() -> None:
    engine = build_voice(fake=True)
    assert isinstance(engine, VoiceEngine)
    assert isinstance(engine.clock, JumpClock)
    assert callable(engine.listen) and engine.set_listening == engine.listen


@pytest.mark.asyncio
async def test_core_loads_voice_as_real_subsystem() -> None:
    from kairo.assistant.daemon import build_kairo

    kairo = build_kairo(fake=True)
    assert kairo.status["voice"].status == "real"
    assert type(kairo.voice).__name__ == "KairoVoice"


@pytest.mark.asyncio
async def test_speak_string_plays_and_reports_heard() -> None:
    bus = Bus()
    engine = build_voice(fake=True, publish=bus.publish)
    bus.clock = engine.clock
    await engine.start(lambda t: None)
    await engine.speak("Hello there, this is Kairo speaking now.")
    ((_, end),) = bus.of(Topic.SPEAKING_END.value)
    assert end == {
        "interrupted": False,
        "heard": "Hello there, this is Kairo speaking now.",
        "turn_id": "",
    }
    assert not engine.is_speaking
    await engine.stop()


@pytest.mark.asyncio
async def test_interrupt_never_waits_for_more_text() -> None:
    engine = build_voice(fake=True)
    await engine.start(lambda t: None)
    never = asyncio.Event()

    async def llm():  # noqa: ANN202
        yield "Here is a long answer that keeps going, "
        await never.wait()  # the model stalls forever
        yield "unreachable"

    task = asyncio.ensure_future(engine.speak(llm()))
    for _ in range(50):
        await asyncio.sleep(0)
        if engine.is_speaking and engine._playback and engine._playback.started:
            break
    await engine.interrupt()
    await asyncio.wait_for(task, 1.0)  # real seconds: must not block
    assert engine.heard_text.split()[:2] == ["Here", "is"] or engine.heard_text == ""

    # Interrupt before any audio and with nothing yielded yet.
    async def silent():  # noqa: ANN202
        await never.wait()
        yield ""

    task = asyncio.ensure_future(engine.speak(silent()))
    await asyncio.sleep(0)
    await engine.interrupt()
    await asyncio.wait_for(task, 1.0)
    await engine.stop()


@pytest.mark.asyncio
async def test_cancelled_speak_silences_audio() -> None:
    engine = build_voice(fake=True)
    await engine.start(lambda t: None)
    never = asyncio.Event()

    async def llm():  # noqa: ANN202
        yield "One two three four five six. "
        await never.wait()
        yield ""

    task = asyncio.ensure_future(engine.speak(llm()))
    for _ in range(500):
        await asyncio.sleep(0)
        if engine._playback is not None and engine._playback.started:
            break
    assert engine.is_speaking
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert not engine.is_speaking
    assert engine.sink.flushes  # the device buffer was dropped
    await engine.stop()


@pytest.mark.asyncio
async def test_queued_speech_is_dropped_by_interrupt() -> None:
    engine = build_voice(fake=True)
    tts = engine.profiles.tts()
    await engine.start(lambda t: None)
    first = asyncio.ensure_future(engine.speak("First sentence that is spoken."))
    second = asyncio.ensure_future(engine.speak("Second sentence never heard."))
    await asyncio.sleep(0)
    await engine.interrupt()
    await asyncio.wait_for(asyncio.gather(first, second), 1.0)
    assert "Second sentence never heard." not in tts.rendered
    await engine.stop()


@pytest.mark.asyncio
async def test_tts_errors_fall_back_to_next_profile() -> None:
    clock = JumpClock()
    bus = Bus(clock=clock)
    broken = FakeTTS(clock=clock, fail_opens=10, name="cloud")
    good = FakeTTS(clock=clock, name="local")
    stt = FakeSTT(clock=clock)
    changes: list[tuple[str, str, str]] = []
    engine = build_voice(
        fake=True,
        clock=clock,
        publish=bus.publish,
        profiles={
            "cloud-fast": VoiceProfile("cloud-fast", "fake", "cloud", 500, 450),
            "local-cpu": VoiceProfile("local-cpu", "fake", "local", 900, 900),
        },
        providers={
            "stt:fake": lambda: stt,
            "tts:cloud": lambda: broken,
            "tts:local": lambda: good,
        },
        on_profile_change=lambda *a: changes.append(a),
    )
    await engine.start(lambda t: None)
    await engine.speak("First try fails, then retries.")  # error 1 -> retry fails too
    assert engine.profiles.current.name == "local-cpu"
    assert changes and changes[0][:2] == ("cloud-fast", "local-cpu")
    assert bus.of("voice.profile_changed")[0][1]["to"] == "local-cpu"
    await engine.speak("Now the local voice works.")
    assert good.rendered == ["Now the local voice works."]
    await engine.stop()


@pytest.mark.asyncio
async def test_latency_breaches_twice_trigger_fallback() -> None:
    clock = JumpClock()
    slow = FakeTTS(clock=clock, first_audio_ms=900.0, name="slow")
    fast = FakeTTS(clock=clock, name="fast")
    engine = build_voice(
        fake=True,
        clock=clock,
        profiles={
            "cloud-fast": VoiceProfile("cloud-fast", "fake", "slow", 500, 450),
            "hybrid": VoiceProfile("hybrid", "fake", "fast", 700, 450),
        },
        providers={
            "stt:fake": lambda: FakeSTT(clock=clock),
            "tts:slow": lambda: slow,
            "tts:fast": lambda: fast,
        },
    )
    await engine.start(lambda t: None)
    await engine.speak("One slow reply here.")
    assert engine.profiles.current.name == "cloud-fast"  # one breach is tolerated
    await engine.speak("Two slow replies here.")
    assert engine.profiles.current.name == "hybrid"
    await engine.stop()


@pytest.mark.asyncio
async def test_common_replies_use_the_clip_cache() -> None:
    engine = build_voice(fake=True, config={"common_clips": ["Done."]})
    tts = engine.profiles.tts()
    await engine.start(lambda t: None)
    for _ in range(20):
        await asyncio.sleep(0)
    assert tts.rendered == ["Done."]  # prewarmed
    await engine.speak("Done.")
    await engine.speak("Opening Spotify.")  # template: rendered on first use
    await engine.speak("Opening Spotify.")
    assert tts.rendered == ["Done.", "Opening Spotify."]
    assert engine.heard_text == "Opening Spotify."
    await engine.stop()

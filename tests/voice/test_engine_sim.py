"""Deterministic full-pipeline simulations on a virtual clock."""

from __future__ import annotations

import pytest

from kairo.assistant.contracts import Transcript
from kairo.voice import latency as L
from kairo.voice.audio.io import FakeAudioSink

from .sim import Bus, audio, finals, make, run, tokens

REPLY = "Sure, playing some music for you now. It is a great song. Enjoy it."


@pytest.mark.asyncio
async def test_wake_turn_reply_barge_in_and_trimmed_history() -> None:
    bus = Bus()
    segs = audio(("s", 600), ("t", 1500), ("s", 1900), ("t", 800, 260), ("s", 2000))
    engine = make(
        segs,
        ["open spotify and play some music", "actually play jazz instead"],
        bus=bus,
        wake_at_ms=[400],
    )
    got: list[Transcript] = []

    async def handler(t: Transcript) -> None:
        got.append(t)
        if len(got) == 1:
            await engine.speak(tokens(engine, REPLY))

    await run(engine, handler)

    assert finals(got) == [
        "open spotify and play some music",
        "actually play jazz instead",
    ]
    keys = bus.keys()
    assert keys[:2] == ["voice.wake", "voice.listening"]
    assert "voice.partial" in keys and keys.index("voice.final") < keys.index(
        "voice.speaking_start"
    )
    # End of turn: heuristic 700 ms of silence after "music", then the final.
    (t_final, p_final), _ = bus.of("voice.final")
    assert p_final["text"] == "open spotify and play some music"
    assert 2100 + 700 <= t_final <= 2100 + 700 + 100
    assert got[0].words[-1].text == "music" and got[0].started_ms >= 600

    # Barge-in: owner speech starts at 4000 ms; audio must stop within
    # 250 + 150 ms of the onset, and stays silent afterwards.
    sink = engine.sink
    assert isinstance(sink, FakeAudioSink)
    ((t_barge, barge),) = bus.of("voice.barge_in")
    assert 4250 <= t_barge <= 4400
    assert sink.audio_end_ms() <= 4000 + 250 + 150
    assert sink.is_playing(3999.0) and not sink.is_playing(4400.0)
    assert engine.latency.samples(L.BARGE_IN_STOP)[0] <= 150

    # History keeps only what was played: a strict prefix of the reply words.
    heard = barge["heard"].split()
    reply_words = REPLY.split()
    assert 0 < len(heard) < len(reply_words)
    assert heard == reply_words[: len(heard)]
    played_ms = sink.audio_end_ms() - sink.timeline[0].start_ms
    assert len(heard) == int((played_ms + 150) // 300)  # midpoint rule, 300 ms per word
    assert engine.spoken_text() == barge["heard"]
    ((_, end),) = bus.of("voice.speaking_end")
    assert end["interrupted"] is True and end["heard"] == barge["heard"]

    # The interrupting speech became the next turn.
    assert got[1].turn_id == barge["turn_id"]
    # First audio about 80 ms (TTS) after the 7-word first phrase was sent.
    assert engine.latency.samples(L.EOS_TO_FIRST_AUDIO)[0] < 1100


@pytest.mark.asyncio
async def test_backchannel_does_not_interrupt_but_long_speech_does() -> None:
    bus = Bus()
    segs = audio(("s", 600), ("t", 600), ("s", 1500), ("t", 400, 300), ("s", 4000))
    engine = make(segs, ["what time is it", "mm-hmm"], bus=bus, wake_at_ms=[300])
    got: list[Transcript] = []

    async def handler(t: Transcript) -> None:
        got.append(t)
        if len(got) == 1:
            await engine.speak("It is three thirty in the afternoon right now.")

    await run(engine, handler)
    assert finals(got) == ["what time is it"]
    assert bus.of("voice.barge_in") == []
    ((_, end),) = bus.of("voice.speaking_end")
    assert end["interrupted"] is False
    assert end["heard"] == "It is three thirty in the afternoon right now."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("said", "speech_ms", "interrupts", "hard"),
    [
        ("stop", 220, True, True),  # hard interrupt before 250 ms
        ("wait", 220, True, True),
        ("shut up", 420, True, True),
        ("yeah", 400, False, False),
        ("okay", 400, False, False),
        ("right", 400, False, False),
        ("mm-hmm", 400, False, False),
        ("yeah", 800, True, False),  # a "backchannel" longer than 600 ms
        ("open chrome", 400, True, False),
        ("hi", 160, False, False),  # under 250 ms of speech
    ],
)
async def test_barge_in_matrix(
    said: str, speech_ms: float, interrupts: bool, hard: bool
) -> None:
    bus = Bus()
    segs = audio(
        ("s", 600), ("t", 600), ("s", 1500), ("t", speech_ms, 300), ("s", 3500)
    )
    engine = make(segs, ["tell me a story", said], bus=bus, wake_at_ms=[300])
    # "hi" is revealed early; "shut up" arrives as one partial
    engine.profiles.stt().ms_per_word = {"hi": 150.0, "shut up": 100.0}.get(said, 200.0)

    async def handler(t: Transcript) -> None:
        if t.text == "tell me a story":
            await engine.speak(
                "Once upon a time there was a small robot who loved music."
            )

    await run(engine, handler)
    barges = bus.of("voice.barge_in")
    assert bool(barges) is interrupts
    if interrupts:
        assert barges[0][1]["hard"] is hard
        onset = 600 + 600 + 1500
        # a long backchannel is only known to be one at 600 ms of speech
        budget = (600 if said == "yeah" else 250) + 150
        assert engine.sink.audio_end_ms() <= onset + budget


@pytest.mark.asyncio
async def test_hold_to_talk_release_ends_turn_immediately() -> None:
    bus = Bus()
    segs = audio(("s", 200), ("t", 1000), ("s", 3000))
    engine = make(
        segs, ["set a timer for five minutes"], bus=bus, config={"mode": "hold"}
    )
    got: list[Transcript] = []
    await engine.start(got.append)
    await engine.ptt_press()
    await engine.clock.advance(0)
    while engine.clock.now_ms() < 1200:
        await engine.clock.sleep(20)
    await engine.ptt_release()
    released = engine.clock.now_ms()
    await engine._input_task
    await engine.stop()
    assert finals(got) == ["set a timer for five minutes"]
    ((t_final, _),) = bus.of("voice.final")
    assert t_final - released <= 80  # STT finalize only, no silence wait


@pytest.mark.asyncio
async def test_follow_up_window_needs_no_wake_word() -> None:
    bus = Bus()
    segs = audio(
        ("s", 300),
        ("t", 600),
        ("s", 1500),
        ("t", 600),
        ("s", 1200),
        ("s", 9000),
        ("t", 600),
        ("s", 1500),
    )
    engine = make(
        segs, ["first question", "second question", "third"], bus=bus, wake_at_ms=[100]
    )
    got: list[Transcript] = []
    await run(engine, got.append)
    # second turn came within 8 s of the first, the third came too late
    assert finals(got) == ["first question", "second question"]
    assert [p["trigger"] for _, p in bus.of("voice.listening") if p.get("on")] == [
        "wake",
        "follow_up",
    ]


@pytest.mark.asyncio
async def test_conversation_mode_and_exit_phrase() -> None:
    bus = Bus()
    segs = audio(
        ("s", 200),
        ("t", 400),
        ("s", 900),
        ("t", 400),
        ("s", 900),
        ("t", 400),
        ("s", 900),
    )
    engine = make(
        segs, ["hello there", "that's all", "ignored"], bus=bus,
        config={"mode": "conversation", "follow_up_s": 0},
    )  # fmt: skip
    got: list[Transcript] = []
    await run(engine, got.append)
    assert finals(got) == ["hello there", "that's all"]
    assert engine.mode == "wake"


@pytest.mark.asyncio
async def test_dictation_returns_cleaned_text() -> None:
    bus = Bus()
    segs = audio(("s", 100), ("t", 1200), ("s", 2000))
    out: list[str] = []
    script = ["um so I I think we should uh ship it"]
    engine = make(
        segs, script, bus=bus, config={"mode": "hold"}, on_dictation=out.append
    )
    handled: list[Transcript] = []
    await engine.start(handled.append)
    await engine.dictation_press()
    while engine.clock.now_ms() < 2400:
        await engine.clock.sleep(20)
    text = await engine.dictation_release()
    await engine._input_task
    await engine.stop()
    assert text == "So I think we should ship it."
    assert out == [text] and handled == []


@pytest.mark.asyncio
async def test_level_events_are_throttled_to_30hz() -> None:
    bus = Bus()
    engine = make(audio(("t", 2000)), [], bus=bus, config={"mode": "hold"})
    await run(engine, lambda t: None)
    levels = bus.of("voice.level")
    assert 45 <= len(levels) <= 61  # 2 s at <= 30 Hz (20 ms frames -> 25 Hz)
    gaps = [b[0] - a[0] for a, b in zip(levels, levels[1:])]
    assert min(gaps) >= 1000 / 30 - 1e-6
    assert (
        all(0.0 <= p["level"] <= 1.0 for _, p in levels)
        and levels[-1][1]["level"] > 0.5
    )


@pytest.mark.asyncio
async def test_no_speech_after_wake_times_out() -> None:
    bus = Bus()
    engine = make(audio(("s", 8000)), ["never"], bus=bus, wake_at_ms=[200])
    got: list[Transcript] = []
    await run(engine, got.append)
    assert got == []
    ons = [p["on"] for _, p in bus.of("voice.listening")]
    assert ons == [True, False]

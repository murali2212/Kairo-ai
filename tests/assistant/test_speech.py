"""Tests for serialized speech output."""

from __future__ import annotations

import asyncio

import pytest

from kairo.assistant.speech import Speaker

from ._fakes import FakeVoice

pytestmark = pytest.mark.asyncio


async def test_utterances_are_serialized_and_streams_feed_in_order() -> None:
    voice = FakeVoice(chunk_delay=0.01)
    flags: list[bool] = []
    speaker = Speaker(voice, on_speaking=flags.append)
    stream = speaker.stream()
    firsts: list[int] = []
    stream.on_first_feed = lambda: firsts.append(1)
    stream.feed("Hello ")
    stream.feed("")
    stream.feed("world.")
    later = speaker.say_soon("Second.")
    await stream.wait()
    stream.feed("ignored after close")
    await later
    assert voice.spoken == ["Hello world.", "Second."]
    assert stream.fed == "Hello world." and stream.started and firsts == [1]
    assert flags == [True, False, True, False] and speaker.utterances == 2
    await speaker.say("   ")
    assert speaker.utterances == 2


async def test_cancel_and_failures_are_contained() -> None:
    class Broken(FakeVoice):
        async def speak(self, text, *, interruptible=True):  # type: ignore[no-untyped-def]
            raise RuntimeError("audio device lost")

        async def interrupt(self) -> None:
            raise RuntimeError("x")

    speaker = Speaker(Broken())
    await speaker.say("hi")  # logged, not raised
    stream = speaker.stream()
    stream.feed("x")
    await stream.wait()  # logged, not raised
    await speaker.interrupt()  # logged, not raised

    slow = Speaker(FakeVoice(chunk_delay=1.0))
    s2 = slow.stream()
    s2.feed("long")
    await asyncio.sleep(0.01)
    s2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await s2.wait()
    s3 = slow.stream()
    await s3.wait()  # never started: returns at once
    assert not s3.started

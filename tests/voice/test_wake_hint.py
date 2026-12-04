"""The wake phrase as local Whisper hears the owner say it."""

from types import SimpleNamespace

import pytest

from kairo.speech.faster_whisper import _probably_noise
from kairo.voice.engine import WAKE_TEXT


@pytest.mark.parametrize("name", ["Kairo", "Kiora", "Kura", "Kyura", "Kira"])
def test_heard_spellings_wake(name: str) -> None:
    match = WAKE_TEXT.match(f"Hey {name}, open notepad.")
    assert match is not None
    assert f"Hey {name}, open notepad."[match.end() :] == "open notepad."


@pytest.mark.parametrize(
    "text", ["Take your open notepad", "Hey, close it.", "Kairo is nice"]
)
def test_other_speech_does_not_wake(text: str) -> None:
    assert WAKE_TEXT.match(text) is None


@pytest.mark.parametrize(
    ("no_speech", "logprob", "noise"),
    [(0.72, -0.89, True), (0.63, -0.87, True), (0.2, -0.9, False), (0.7, -0.4, False)],
)
def test_hint_hallucinations_are_dropped(
    no_speech: float, logprob: float, noise: bool
) -> None:
    segment = SimpleNamespace(no_speech_prob=no_speech, avg_logprob=logprob)
    assert _probably_noise(segment) is noise

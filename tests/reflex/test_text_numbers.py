"""Normalisation, number words, durations and clock times."""

from __future__ import annotations

from datetime import datetime

import pytest

from kairo.reflex.numbers import (
    describe_duration,
    parse_clock,
    parse_duration,
    parse_number,
    words_to_numbers,
)
from kairo.reflex.text import (
    Utterance,
    has_deixis,
    looks_like_secret,
    normalize,
    redact_secrets,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Hey Kairo, can you please open Spotify?", "open spotify"),
        ("um, uh, open chrome na", "open chrome"),
        ("Kairo open VS Code please", "open vs code"),
        ("I want you to quickly open notepad yaar", "open notepad"),
        (
            "could you just turn the volume up a bit please kairo",
            "turn the volume up a bit",
        ),
        ("What’s 15% of 80?", "what's 15% of 80"),
        ("open github.com/foo/bar.", "open github.com/foo/bar"),
        ("set a timer for 7:30 pm.", "set a timer for 7:30 pm"),
        ("Thank you.", "thank you"),
        ("ok", "ok"),
        ("please", ""),
        ("“Open” Chrome—now", "open chrome"),
        ("1,000 plus 2,500", "1000 plus 2500"),
        ("rock & roll", "rock and roll"),
        ("hey cairo, open slack", "open slack"),
    ],
)
def test_normalize(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


def test_segmented_keeps_commas_as_separators() -> None:
    u = Utterance.of("Chrome on the left, Terminal on the right")
    assert u.text == "chrome on the left terminal on the right"
    assert u.segmented == "chrome on the left , terminal on the right"


def test_num_view_is_lazy_and_converts() -> None:
    u = Utterance.of("set volume to thirty five")
    assert u.text == "set volume to thirty five"
    assert u.num == "set volume to 35"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("thirty five", "35"),
        ("two point five hours", "2.5 hours"),
        ("one hundred and five", "105"),
        ("a hundred", "100"),
        ("2 lakh", "200000"),
        ("one crore", "10000000"),
        ("twenty-five", "25"),
        ("one two three", "1 2 3"),
        ("five twenty", "5 20"),
        ("three thousand four hundred", "3400"),
        ("10 - 3 - 2", "10 - 3 - 2"),
        ("open one note", "open 1 note"),
        ("point to the button", "point to the button"),
    ],
)
def test_words_to_numbers(text: str, expected: str) -> None:
    assert words_to_numbers(text) == expected


def test_parse_number() -> None:
    assert parse_number("forty two") == 42
    assert parse_number("1,500") == 1500
    assert parse_number("chrome") is None
    assert parse_number("") is None


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("5 minutes", 300),
        ("1 hour 30 minutes", 5400),
        ("1 hour and 30 minutes", 5400),
        ("an hour and a half", 5400),
        ("2 and a half minutes", 150),
        ("half an hour", 1800),
        ("90 seconds", 90),
        ("10 min", 600),
        ("1.5 hours", 5400),
        ("a minute", 60),
        ("a couple of minutes", 120),
        ("5", None),
        ("1 hour and", None),
        ("25 hours", None),
        ("0 minutes", None),
        ("five apples", None),
    ],
)
def test_parse_duration(text: str, seconds: int | None) -> None:
    assert parse_duration(text) == seconds


def test_describe_duration() -> None:
    assert describe_duration(5400) == "1 hour 30 minutes"
    assert describe_duration(61) == "1 minute 1 second"
    assert describe_duration(0) == "0 seconds"


NOW = datetime(2026, 1, 5, 9, 0)


@pytest.mark.parametrize(
    ("text", "when", "label"),
    [
        ("7 am", datetime(2026, 1, 6, 7, 0), "7:00 AM"),
        ("7 30 pm", datetime(2026, 1, 5, 19, 30), "7:30 PM"),
        ("7:30", datetime(2026, 1, 5, 19, 30), "7:30 PM"),
        ("10", datetime(2026, 1, 5, 10, 0), "10:00 AM"),
        ("noon", datetime(2026, 1, 5, 12, 0), "12:00 PM"),
        ("midnight", datetime(2026, 1, 6, 0, 0), "12:00 AM"),
        ("18 45", datetime(2026, 1, 5, 18, 45), "6:45 PM"),
        ("6 in the morning", datetime(2026, 1, 6, 6, 0), "6:00 AM"),
    ],
)
def test_parse_clock(text: str, when: datetime, label: str) -> None:
    assert parse_clock(text, NOW) == (when, label)


@pytest.mark.parametrize("text", ["13 pm", "25", "7 75", "soon"])
def test_parse_clock_rejects(text: str) -> None:
    assert parse_clock(text, NOW) is None


def test_deixis() -> None:
    assert has_deixis("put this on the left")
    assert has_deixis("close it")
    assert not has_deixis("adjust the volume")  # "it" inside a word is not deixis


@pytest.mark.parametrize(
    "raw",
    [
        "my key is sk-proj-abcdefgh12345678ijkl",
        "sk-ant-api03-AbCdEf123456789xyz",
        "AIzaSyA1234567890abcdefghijk",
        "gsk_abcdefghijklmnop1234567890",
        "token ghp_abcdefghijklmnopqrstuv123456",
        "it is s k dash abc123",
        "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7",
    ],
)
def test_secret_detection(raw: str) -> None:
    assert looks_like_secret(raw)
    assert "[secret]" in redact_secrets(raw)


@pytest.mark.parametrize(
    "raw",
    ["open github.com/openai/whisper", "set volume to 30", "play despacito", "sk"],
)
def test_no_false_secret(raw: str) -> None:
    assert not looks_like_secret(raw)

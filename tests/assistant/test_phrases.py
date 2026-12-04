"""Spoken filler lines fit the request and do not repeat back to back."""

import random

import pytest

from kairo.assistant.phrases import PHRASES, Phrases, ack_category


@pytest.mark.parametrize(
    ("text", "role", "category"),
    [
        ("what is on my screen", "vision", "screen"),
        ("search for games in the store", "smart", "search"),
        ("open the store", "smart", "action"),
        ("why is the sky blue", "smart", "think"),
    ],
)
def test_category(text: str, role: str, category: str) -> None:
    assert ack_category(text, role) == category


@pytest.mark.parametrize("category", sorted(PHRASES))
def test_never_the_same_line_twice_in_a_row(category: str) -> None:
    phrases = Phrases(random.Random(0))
    lines = [phrases.pick(category) for _ in range(100)]
    assert all(a != b for a, b in zip(lines, lines[1:]))
    assert set(lines) <= set(PHRASES[category])

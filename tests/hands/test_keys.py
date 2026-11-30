"""Hotkey parsing and SendInput event plans."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.hands.api import Rect
from kairo.hands.keys import (
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    MODIFIERS,
    VK,
    Chord,
    canonical_key,
    decode_text,
    mouse_absolute,
    parse_hotkey,
    plan_chord,
    plan_text,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ctrl+s", [Chord(("ctrl",), "s")]),
        ("Ctrl + Shift + S", [Chord(("ctrl", "shift"), "s")]),
        ("shift+ctrl+s", [Chord(("ctrl", "shift"), "s")]),
        ("alt+F4", [Chord(("alt",), "f4")]),
        ("win+d", [Chord(("win",), "d")]),
        ("win", [Chord((), "win")]),
        ("ctrl++", [Chord(("ctrl",), "plus")]),
        ("ctrl+-", [Chord(("ctrl",), "minus")]),
        ("ctrl+k, ctrl+s", [Chord(("ctrl",), "k"), Chord(("ctrl",), "s")]),
        ("ctrl+k ctrl+s", [Chord(("ctrl",), "k"), Chord(("ctrl",), "s")]),
        ("control+page down", [Chord(("ctrl",), "pagedown")]),
        ("Escape", [Chord((), "esc")]),
        ("cmd+c", [Chord(("ctrl",), "c")]),
        ("alt+up arrow", [Chord(("alt",), "up")]),
        ("print screen", [Chord((), "printscreen")]),
    ],
)
def test_parse_hotkey(text: str, expected: list[Chord]) -> None:
    assert parse_hotkey(text) == expected


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "ctrl+", "ctrl+banana", "a+b", "ctrl+ctrl+s", "ctrl+alt+delete"],
)
def test_parse_hotkey_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_hotkey(bad)


def test_canonical_key() -> None:
    assert canonical_key("Return") == "enter"
    assert canonical_key("PgDn") == "pagedown"
    with pytest.raises(ValueError):
        canonical_key("hyperdrive")


_KEYS = sorted(k for k in VK if k not in MODIFIERS and len(k) > 1 or k.isalnum())


@given(
    mods=st.lists(st.sampled_from(MODIFIERS), unique=True, max_size=4),
    key=st.sampled_from([k for k in _KEYS if k not in MODIFIERS]),
)
def test_parse_round_trip(mods: list[str], key: str) -> None:
    chord = Chord(tuple(m for m in MODIFIERS if m in mods), key)
    if {"ctrl", "alt"} <= set(mods) and key == "delete":
        return
    assert parse_hotkey(str(chord)) == [chord]
    assert parse_hotkey(" + ".join([*reversed(mods), key]).upper()) == [chord]


def test_plan_chord_order_and_extended_flags() -> None:
    events = plan_chord(Chord(("ctrl", "shift"), "left"))
    assert [(e.vk, e.up) for e in events] == [
        (0x11, False),
        (0x10, False),
        (0x25, False),
        (0x25, True),
        (0x10, True),
        (0x11, True),
    ]
    assert events[2].flags & KEYEVENTF_EXTENDEDKEY
    assert not events[0].flags & KEYEVENTF_EXTENDEDKEY


def test_plan_text_unicode_and_newlines() -> None:
    events = plan_text("a\r\nb😀")
    assert events[0].flags == KEYEVENTF_UNICODE and events[0].scan == ord("a")
    assert events[1].flags == KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
    assert (events[2].vk, events[3].vk) == (0x0D, 0x0D)  # one Enter, not two
    # emoji is a surrogate pair: 2 code units x (down, up)
    assert len(events) == 2 + 2 + 2 + 4
    assert {e.scan for e in events[-4:]} == {0xD83D, 0xDE00}


@given(st.text(max_size=50))
def test_plan_text_round_trip(text: str) -> None:
    expected = text.replace("\r\n", "\n").replace("\r", "\n")
    assert decode_text(plan_text(text)) == expected


def test_mouse_absolute() -> None:
    virtual = Rect(0, 0, 4480, 1440)
    assert mouse_absolute(0, 0, virtual) == (0, 0)
    assert mouse_absolute(4479, 1439, virtual) == (65535, 65535)
    assert mouse_absolute(99999, -5, virtual) == (65535, 0)  # clamped
    neg = Rect(-1920, 0, 3840, 1080)
    assert mouse_absolute(-1920, 0, neg) == (0, 0)
    assert mouse_absolute(0, 540, neg)[0] == round(1920 * 65535 / 3839)

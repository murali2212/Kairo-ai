"""Keyboard shortcut parsing and SendInput event planning (pure, OS-neutral).

``parse_hotkey("ctrl+shift+s")`` -> ``[Chord(("ctrl", "shift"), "s")]``.
Several chords may be given separated by commas or spaces
("ctrl+k, ctrl+s"). :func:`plan_chord` and :func:`plan_text` turn chords and
text into the exact key-event sequence the Windows backend sends with
``SendInput`` so that sequence is unit-tested on Linux.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kairo.hands.api import Rect

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MODIFIERS: tuple[str, ...] = ("ctrl", "alt", "shift", "win")
_MOD_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}

VK: dict[str, int] = {
    **{chr(c).lower(): c for c in range(0x41, 0x5B)},
    **{str(d): 0x30 + d for d in range(10)},
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
    **{f"num{d}": 0x60 + d for d in range(10)},
    "enter": 0x0D,
    "esc": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "capslock": 0x14,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "pause": 0x13,
    "menu": 0x5D,
    "multiply": 0x6A,
    "add": 0x6B,
    "subtract": 0x6D,
    "decimal": 0x6E,
    "divide": 0x6F,
    ";": 0xBA,
    "plus": 0xBB,  # the =/+ key
    ",": 0xBC,
    "minus": 0xBD,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
    "volumemute": 0xAD,
    "volumedown": 0xAE,
    "volumeup": 0xAF,
    "nexttrack": 0xB0,
    "prevtrack": 0xB1,
    "stop": 0xB2,
    "playpause": 0xB3,
    "browserback": 0xA6,
    "browserforward": 0xA7,
    "browserrefresh": 0xA8,
    **_MOD_VK,
}

EXTENDED_VKS = frozenset(
    {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E}
    | {0x5B, 0x5D, 0x6F, 0x90}
    | set(range(0xA6, 0xB8))
)

_ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "cmd": "ctrl",
    "command": "ctrl",
    "option": "alt",
    "opt": "alt",
    "windows": "win",
    "super": "win",
    "meta": "win",
    "start": "win",
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "ins": "insert",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "pgdown": "pagedown",
    "spacebar": "space",
    "bksp": "backspace",
    "back": "backspace",
    "prtsc": "printscreen",
    "prtscn": "printscreen",
    "printscr": "printscreen",
    "caps": "capslock",
    "apps": "menu",
    "contextmenu": "menu",
    "uparrow": "up",
    "downarrow": "down",
    "leftarrow": "left",
    "rightarrow": "right",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "=": "plus",
    "equals": "plus",
    "equal": "plus",
    "+": "plus",
    "-": "minus",
    "dash": "minus",
    "hyphen": "minus",
    "comma": ",",
    "period": ".",
    "dot": ".",
    "slash": "/",
    "backslash": "\\",
    "semicolon": ";",
    "quote": "'",
    "apostrophe": "'",
    "backtick": "`",
    "grave": "`",
    "tilde": "`",
    "mute": "volumemute",
    "play": "playpause",
    "next": "nexttrack",
    "previous": "prevtrack",
    "prev": "prevtrack",
    "previoustrack": "prevtrack",
}
_MULTIWORD = re.compile(
    r"\b(page|print|caps|num|scroll|volume|play|next|previous|prev|"
    r"up|down|left|right|context|space|browser)\s+"
    r"(up|down|screen|lock|mute|pause|track|arrow|menu|bar|back|forward|refresh)\b"
)


@dataclass(frozen=True, slots=True)
class Chord:
    """Modifiers held while ``key`` is pressed. Names are canonical."""

    modifiers: tuple[str, ...]
    key: str

    def __str__(self) -> str:
        return "+".join((*self.modifiers, self.key))


@dataclass(frozen=True, slots=True)
class KeyEvent:
    vk: int
    scan: int
    flags: int

    @property
    def up(self) -> bool:
        return bool(self.flags & KEYEVENTF_KEYUP)


def canonical_key(name: str) -> str:
    """Canonical key name, or ``ValueError`` for an unknown key."""
    key = name.strip().lower()
    if len(key) > 1:
        key = key.replace(" ", "").replace("_", "")
    key = _ALIASES.get(key, key)
    if key not in VK:
        raise ValueError(f"unknown key {name!r}")
    return key


def parse_hotkey(text: str) -> list[Chord]:
    """Parse ``"ctrl+shift+s"``, ``"Alt + F4"``, ``"ctrl++"`` or
    ``"ctrl+k, ctrl+s"`` into chords. Raises ``ValueError`` when invalid."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("no keys given")
    norm = _MULTIWORD.sub(r"\1\2", text.strip().lower())
    norm = re.sub(r"\s*\+\s*", "+", norm)
    chords = [c for c in re.split(r"\s*,\s*|\s+", norm) if c]
    out = [_parse_chord(c) for c in chords]
    if not out:
        raise ValueError("no keys given")
    for chord in out:
        if {"ctrl", "alt"} <= set(chord.modifiers) and chord.key == "delete":
            raise ValueError("Ctrl+Alt+Delete can only be pressed by a person")
    return out


def _parse_chord(chord: str) -> Chord:
    if chord.endswith("++") or chord == "+":
        parts = [p for p in chord[:-1].split("+") if p] + ["plus"]
    else:
        parts = chord.split("+")
    if any(not p for p in parts):
        raise ValueError(f"malformed shortcut {chord!r}")
    names = [canonical_key(p) for p in parts]
    mods = [n for n in names if n in MODIFIERS]
    keys = [n for n in names if n not in MODIFIERS]
    if len(keys) > 1:
        raise ValueError(f"only one non-modifier key per chord: {chord!r}")
    if len(set(mods)) != len(mods):
        raise ValueError(f"repeated modifier in {chord!r}")
    if not keys:  # a lone modifier ("win") is a valid key press
        key = mods.pop()
    else:
        key = keys[0]
    ordered = tuple(m for m in MODIFIERS if m in mods)
    return Chord(ordered, key)


def _key(vk: int, up: bool) -> KeyEvent:
    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
    return KeyEvent(vk, 0, flags | (KEYEVENTF_KEYUP if up else 0))


def plan_chord(chord: Chord) -> list[KeyEvent]:
    """Modifiers down, key down, key up, modifiers up (reverse order)."""
    mods = [VK[m] for m in chord.modifiers]
    key = VK[chord.key]
    return (
        [_key(v, False) for v in mods]
        + [_key(key, False), _key(key, True)]
        + [_key(v, True) for v in reversed(mods)]
    )


def plan_text(text: str) -> list[KeyEvent]:
    """Unicode typing: each UTF-16 code unit as a KEYEVENTF_UNICODE down/up pair
    (surrogate pairs included); newlines become Enter, tabs Tab."""
    events: list[KeyEvent] = []
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for ch in text:
        if ch == "\n":
            events += [_key(0x0D, False), _key(0x0D, True)]
            continue
        if ch == "\t":
            events += [_key(0x09, False), _key(0x09, True)]
            continue
        data = ch.encode("utf-16-le")
        for i in range(0, len(data), 2):
            unit = int.from_bytes(data[i : i + 2], "little")
            events.append(KeyEvent(0, unit, KEYEVENTF_UNICODE))
            events.append(KeyEvent(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    return events


def decode_text(events: list[KeyEvent]) -> str:
    """Inverse of :func:`plan_text` for key-down events (used by tests/fake)."""
    units = bytearray()
    out: list[str] = []
    for ev in events:
        if ev.up:
            continue
        if ev.flags & KEYEVENTF_UNICODE:
            units += ev.scan.to_bytes(2, "little")
            continue
        if units:
            out.append(units.decode("utf-16-le"))
            units.clear()
        out.append({0x0D: "\n", 0x09: "\t"}.get(ev.vk, ""))
    if units:
        out.append(units.decode("utf-16-le"))
    return "".join(out)


def mouse_absolute(x: int, y: int, virtual: Rect) -> tuple[int, int]:
    """SendInput absolute coordinates (0..65535) for a virtual-desktop point,
    for ``MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK``."""
    w, h = max(2, virtual.width), max(2, virtual.height)
    px = min(max(x, virtual.x), virtual.right - 1) - virtual.x
    py = min(max(y, virtual.y), virtual.bottom - 1) - virtual.y
    return round(px * 65535 / (w - 1)), round(py * 65535 / (h - 1))


__all__ = [
    "Chord",
    "KeyEvent",
    "MODIFIERS",
    "VK",
    "canonical_key",
    "decode_text",
    "mouse_absolute",
    "parse_hotkey",
    "plan_chord",
    "plan_text",
]

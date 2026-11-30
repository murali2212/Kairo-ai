"""Keyboard/mouse via ``SendInput`` and the clipboard via ``win32clipboard``.

The key sequences come from the pure planners in :mod:`kairo.hands.keys`.
``SendInput`` returns how many events Windows accepted; 0 usually means UIPI
blocked input to an elevated (admin) window, which is reported, not ignored.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as W
from typing import Any, Optional, Sequence

from kairo.hands.api import ErrorCode, HandsError
from kairo.hands.keys import Chord, KeyEvent, mouse_absolute, plan_chord, plan_text

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x1, 0x8000, 0x4000
_BUTTONS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}
CHUNK = 32  # events per SendInput call; very long bursts get dropped by some apps
CF_UNICODETEXT = 13


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", W.WORD),
        ("wScan", W.WORD),
        ("dwFlags", W.DWORD),
        ("time", W.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", W.LONG),
        ("dy", W.LONG),
        ("mouseData", W.DWORD),
        ("dwFlags", W.DWORD),
        ("time", W.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", W.DWORD), ("wParamL", W.WORD), ("wParamH", W.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]


def key_inputs(events: Sequence[KeyEvent]) -> list[INPUT]:
    out = []
    for ev in events:
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.u.ki = KEYBDINPUT(ev.vk, ev.scan, ev.flags, 0, 0)
        out.append(inp)
    return out


class SendInputDevice:
    """``InputDevice`` over ``SendInput``."""

    def __init__(self, user32: Any = None) -> None:
        self.user32 = user32 or ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        self.user32.SendInput.argtypes = [W.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self.user32.SendInput.restype = W.UINT

    def _send(self, inputs: Sequence[INPUT]) -> None:
        for i in range(0, len(inputs), CHUNK):
            chunk = inputs[i : i + CHUNK]
            arr = (INPUT * len(chunk))(*chunk)
            sent = self.user32.SendInput(len(chunk), arr, ctypes.sizeof(INPUT))
            if sent != len(chunk):
                raise HandsError(
                    ErrorCode.PERMISSION_DENIED,
                    "Windows blocked the input. Is an admin window in front?",
                    detail=f"SendInput accepted {sent}/{len(chunk)}",
                )
            if i + CHUNK < len(inputs):
                time.sleep(0.004)

    def type_text(self, text: str) -> None:
        self._send(key_inputs(plan_text(text)))

    def press_chords(self, chords: Sequence[Chord]) -> None:
        for chord in chords:
            self._send(key_inputs(plan_chord(chord)))
            time.sleep(0.03)

    def click(self, x: int, y: int, *, button: str = "left", count: int = 1) -> None:
        from kairo.hands.api import Rect

        m = self.user32.GetSystemMetrics
        virtual = Rect(m(76), m(77), m(78), m(79))
        dx, dy = mouse_absolute(x, y, virtual)
        down, up = _BUTTONS[button]
        flags = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        seq = [MOUSEINPUT(dx, dy, 0, flags | MOUSEEVENTF_MOVE, 0, 0)]
        for _ in range(count):
            seq += [
                MOUSEINPUT(dx, dy, 0, flags | down, 0, 0),
                MOUSEINPUT(dx, dy, 0, flags | up, 0, 0),
            ]
        inputs = []
        for mi in seq:
            inp = INPUT(type=INPUT_MOUSE)
            inp.u.mi = mi
            inputs.append(inp)
        self._send(inputs)


class Win32Clipboard:
    """``Clipboard`` over pywin32's ``win32clipboard`` (retries while busy)."""

    def _open(self) -> Any:
        try:
            import win32clipboard
        except ImportError as exc:
            raise HandsError(
                ErrorCode.UNAVAILABLE, "Clipboard support (pywin32) isn't installed."
            ) from exc
        for _ in range(25):  # another app may hold it for a moment
            try:
                win32clipboard.OpenClipboard()
                return win32clipboard
            except Exception:
                time.sleep(0.02)
        raise HandsError(ErrorCode.FAILED, "Another app is holding the clipboard.")

    def get_text(self) -> Optional[str]:
        cb = self._open()
        try:
            if not cb.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return None
            return str(cb.GetClipboardData(CF_UNICODETEXT))
        finally:
            cb.CloseClipboard()

    def set_text(self, text: Optional[str]) -> None:
        cb = self._open()
        try:
            cb.EmptyClipboard()
            if text is not None:
                cb.SetClipboardData(CF_UNICODETEXT, text)
        finally:
            cb.CloseClipboard()


__all__ = ["INPUT", "SendInputDevice", "Win32Clipboard", "key_inputs"]

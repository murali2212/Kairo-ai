"""Assemble the real Windows ``HandsBackend`` (every call runs in a worker
thread via ``asyncio.to_thread``)."""

from __future__ import annotations

import sys

from kairo.hands.api import HandsBackend


def windows_backend() -> HandsBackend:
    if sys.platform != "win32":
        raise RuntimeError("the Windows Hands driver needs Windows")
    from kairo.hands.sysinfo import PsutilInfo
    from kairo.hands.windows.apps import ShellLauncher, WindowsApps
    from kairo.hands.windows.devices import (
        Brightness,
        CoreAudio,
        MssCapture,
        WindowsPower,
        WindowsToggles,
    )
    from kairo.hands.windows.files import windows_file_system
    from kairo.hands.windows.input import SendInputDevice, Win32Clipboard
    from kairo.hands.windows.media_notify import WindowsToasts, WinRTMedia
    from kairo.hands.windows.shell import PowerShell
    from kairo.hands.windows.uia import UiaAutomation
    from kairo.hands.windows.win32 import Win32WindowManager

    keys = SendInputDevice()
    return HandsBackend(
        name="windows",
        windows=Win32WindowManager(),
        apps=WindowsApps(),
        launcher=ShellLauncher(),
        input=keys,
        uia=UiaAutomation(),
        clipboard=Win32Clipboard(),
        audio=CoreAudio(),
        display=Brightness(),
        toggles=WindowsToggles(),
        media=WinRTMedia(keys),
        fs=windows_file_system(),
        shell=PowerShell(),
        notifier=WindowsToasts(),
        power=WindowsPower(),
        info=PsutilInfo(),
        capture=MssCapture(),
        threaded=True,
        poll_interval_s=0.15,
        settle_s=5.0,
    )


__all__ = ["windows_backend"]

"""Hands tool providers, one per tool group."""

from __future__ import annotations

from kairo.hands.providers.apps import AppsProvider
from kairo.hands.providers.base import HandsContext, Provider
from kairo.hands.providers.files import FilesProvider
from kairo.hands.providers.interact import (
    ClipboardProvider,
    InputProvider,
    UiaProvider,
)
from kairo.hands.providers.media import MediaProvider
from kairo.hands.providers.shell import (
    NotifyProvider,
    ShellProvider,
    TimerProvider,
    TimerService,
)
from kairo.hands.providers.system import SystemProvider
from kairo.hands.providers.web import WebProvider
from kairo.hands.providers.windows import WindowsProvider


def all_providers(ctx: HandsContext, timers: TimerService) -> list[Provider]:
    """Every Hands provider sharing ``ctx``."""
    return [
        AppsProvider(ctx),
        WindowsProvider(ctx),
        WebProvider(ctx),
        FilesProvider(ctx),
        MediaProvider(ctx),
        SystemProvider(ctx),
        ClipboardProvider(ctx),
        InputProvider(ctx),
        UiaProvider(ctx),
        ShellProvider(ctx),
        NotifyProvider(ctx),
        TimerProvider(ctx, timers),
    ]


__all__ = [
    "AppsProvider",
    "ClipboardProvider",
    "FilesProvider",
    "HandsContext",
    "InputProvider",
    "MediaProvider",
    "NotifyProvider",
    "Provider",
    "ShellProvider",
    "SystemProvider",
    "TimerProvider",
    "TimerService",
    "UiaProvider",
    "WebProvider",
    "WindowsProvider",
    "all_providers",
]

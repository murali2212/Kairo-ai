"""Kairo Voice: real-time, streaming, interruptible voice engine.

``import kairo.voice`` is cheap; numpy and providers load on first use.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kairo.voice.build import build_voice
    from kairo.voice.engine import KairoVoice

__all__ = ["KairoVoice", "build_voice"]


def __getattr__(name: str) -> Any:
    if name == "build_voice":
        from kairo.voice.build import build_voice

        return build_voice
    if name == "KairoVoice":
        from kairo.voice.engine import KairoVoice

        return KairoVoice
    raise AttributeError(name)

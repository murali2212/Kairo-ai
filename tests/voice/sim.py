"""Helpers for deterministic full-pipeline simulations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from kairo.assistant.contracts import Transcript
from kairo.voice import build_voice
from kairo.voice.engine import KairoVoice

from .conftest import silence, tone


@dataclass
class Bus:
    events: list[tuple[float, str, dict[str, Any]]] = field(default_factory=list)
    clock: Any = None

    def publish(self, topic: Any, payload: Any) -> None:
        key = topic.value if hasattr(topic, "value") else str(topic)
        t = self.clock.now_ms() if self.clock else 0.0
        self.events.append((t, key, dict(payload)))

    def of(self, key: str) -> list[tuple[float, dict[str, Any]]]:
        return [(t, p) for t, k, p in self.events if k == key]

    def keys(self) -> list[str]:
        return [k for _, k, _ in self.events if k != "voice.level"]


def audio(*segments: tuple[str, float] | tuple[str, float, float]) -> Any:
    """("s", ms) silence or ("t", ms[, freq]) voiced tone."""
    parts = []
    for seg in segments:
        if seg[0] == "s":
            parts.append(silence(seg[1]))
        else:
            parts.append(tone(seg[1], seg[2] if len(seg) > 2 else 180.0))
    return parts


async def tokens(
    engine: KairoVoice, text: str, delay_ms: float = 10.0
) -> AsyncIterator[str]:
    for word in text.split(" "):
        await engine.clock.sleep(delay_ms)
        yield word + " "


async def run(engine: KairoVoice, handler: Any) -> None:
    await engine.start(handler)
    assert engine._input_task is not None
    await engine._input_task
    for _ in range(500):  # keep virtual time moving until spawned work is done
        if not any(not t.done() for t in engine._tasks):
            break
        await engine.clock.advance(20)
    await engine.stop()


def make(segments: list[Any], script: list[str], *, bus: Bus, **kw: Any) -> KairoVoice:
    engine = build_voice(
        fake=True, fake_audio=segments, fake_script=script, publish=bus.publish, **kw
    )
    bus.clock = engine.clock
    return engine


def finals(received: list[Transcript]) -> list[str]:
    return [t.text for t in received]

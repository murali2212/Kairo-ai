"""``python -m kairo.voice.bench``: per-stage latency p50/p95 as JSON.

* ``simulated``: the real engine with fake audio/STT/TTS on a virtual clock
  (wake -> turn -> streamed reply -> barge-in), repeated ``--runs`` times.
  This measures the engine's own scheduling (turn detection, chunking,
  playback, barge-in stop), not provider latency.
* ``compute``: wall-clock cost of the per-frame hot path (VAD, AEC, chunker).
* Real profiles report availability; with ``--live`` an available profile is
  measured by synthesising a phrase (TTS first audio) through its provider.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from typing import Any

import numpy as np

from kairo.voice.latency import LatencyTracker, percentile


def _tone(ms: float, freq: float) -> np.ndarray:
    t = np.arange(int(16 * ms)) / 16000
    return (0.3 * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16)


async def simulate_once(seed: int) -> LatencyTracker:
    from kairo.voice import build_voice

    gap = 1800 + 40 * (seed % 5)
    segs = [
        np.zeros(16 * 600, np.int16),
        _tone(1200, 180),
        np.zeros(16 * gap, np.int16),
        _tone(700, 260),
        np.zeros(16 * 2000, np.int16),
    ]
    engine = build_voice(
        fake=True, fake_audio=segs, fake_script=["open my notes app", "no, open mail"],
        wake_at_ms=[400],
    )  # fmt: skip
    replies: list[str] = []

    async def handler(t: Any) -> None:
        replies.append(t.text)
        if len(replies) == 1:
            await engine.speak(
                "Sure, opening your notes app now. It will take a moment."
            )

    await engine.start(handler)
    assert engine._input_task is not None
    await engine._input_task
    for _ in range(300):
        if all(t.done() for t in engine._tasks):
            break
        await engine.clock.advance(20)  # type: ignore[attr-defined]
    await engine.stop()
    return engine.latency


def simulated(runs: int) -> dict[str, Any]:
    merged: dict[str, list[float]] = {}
    for i in range(runs):
        tracker = asyncio.run(simulate_once(i))
        for stage in tracker.summary():
            merged.setdefault(stage, []).extend(tracker.samples(stage))
    return {s: _stats(v) for s, v in sorted(merged.items())}


def compute(frames: int = 2000) -> dict[str, Any]:
    from kairo.voice.aec import ReferenceGate
    from kairo.voice.audio.frames import AudioFrame
    from kairo.voice.chunker import PhraseChunker
    from kairo.voice.vad import EnergyVAD

    rng = np.random.default_rng(0)
    data = (rng.standard_normal((frames, 320)) * 3000).astype(np.int16)
    out: dict[str, Any] = {}
    vad, gate = EnergyVAD(), ReferenceGate()
    for name, fn in (
        ("energy_vad_us_per_frame", lambda f: vad.process(f)),
        (
            "reference_gate_us_per_frame",
            lambda f: (gate.push_far(f.samples, 16000), gate.process(f)),
        ),
    ):
        times = []
        for row in data:
            t0 = time.perf_counter()
            fn(AudioFrame(row))
            times.append((time.perf_counter() - t0) * 1e6)
        out[name] = _stats(times)
    text = (
        "Sure, here is the plan. First open the app, e.g. Notes v2.1. Then write. " * 20
    )
    times = []
    for _ in range(20):
        c = PhraseChunker()
        t0 = time.perf_counter()
        for tok in text.split(" "):
            c.push(tok + " ")
        c.flush()
        times.append((time.perf_counter() - t0) * 1e6 / len(text.split(" ")))
    out["chunker_us_per_token"] = _stats(times)
    return out


async def live_tts(profile_name: str) -> dict[str, Any]:
    from kairo.voice.clock import RealClock
    from kairo.voice.config import VoiceConfig
    from kairo.voice.profiles import DEFAULT_PROFILES
    from kairo.voice.providers import ProviderFactory
    from kairo.voice.secrets import default_lookup

    factory = ProviderFactory(VoiceConfig(), clock=RealClock(), secrets=default_lookup)
    profile = DEFAULT_PROFILES[profile_name]
    ok, why = factory.available(profile)
    if not ok:
        return {"available": False, "reason": why}
    tts = factory.tts(profile.tts)
    times = []
    for _ in range(5):
        t0 = time.perf_counter()
        session = await tts.open()
        await session.send_text("Okay, that is done.")
        await session.end_input()
        async for chunk in session:
            if len(chunk.audio):
                times.append((time.perf_counter() - t0) * 1000)
                await session.cancel()
                break
    return {"available": True, "tts_first_audio_ms": _stats(times)}


def _stats(values: list[float]) -> dict[str, float]:
    return {
        "n": len(values),
        "p50": round(percentile(values, 50), 3),
        "p95": round(percentile(values, 95), 3),
    }


def main(argv: list[str] | None = None) -> dict[str, Any]:
    ap = argparse.ArgumentParser(prog="python -m kairo.voice.bench")
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--live", action="store_true", help="call real providers (network)")
    args = ap.parse_args(argv)
    from kairo.voice.clock import RealClock
    from kairo.voice.config import VoiceConfig
    from kairo.voice.profiles import DEFAULT_PROFILES
    from kairo.voice.providers import ProviderFactory
    from kairo.voice.secrets import default_lookup

    factory = ProviderFactory(VoiceConfig(), clock=RealClock(), secrets=default_lookup)
    profiles: dict[str, Any] = {}
    for name, profile in DEFAULT_PROFILES.items():
        if args.live:
            profiles[name] = asyncio.run(live_tts(name))
        else:
            ok, why = factory.available(profile)
            profiles[name] = {"available": ok, "reason": why}
    report = {
        "simulated": simulated(args.runs),
        "compute": compute(),
        "profiles": profiles,
    }
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    main()

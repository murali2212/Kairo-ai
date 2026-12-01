"""Latency budgets measured by ``kairo.voice.bench`` (no network)."""

from __future__ import annotations

import json

from kairo.voice import bench


def test_simulated_pipeline_meets_barge_in_and_tts_budgets() -> None:
    stats = bench.simulated(runs=3)
    assert stats["barge_in_stop"]["p95"] <= 150.0  # spec: < 150 ms
    assert stats["tts_first_audio"]["p95"] <= 100.0  # fake TTS 80 ms + scheduling
    assert stats["wake_to_listening"]["p95"] <= 30.0  # spec: < 30 ms to "listening"


def test_hot_path_compute_budget() -> None:
    c = bench.compute(frames=500)
    assert c["energy_vad_us_per_frame"]["p50"] < 500.0  # 20 ms frame budget
    assert c["reference_gate_us_per_frame"]["p50"] < 2000.0
    assert c["chunker_us_per_token"]["p50"] < 500.0


def test_main_prints_json(capsys) -> None:  # noqa: ANN001
    report = bench.main(["--runs", "1"])
    printed = json.loads(capsys.readouterr().out)
    assert printed.keys() == report.keys() == {"simulated", "compute", "profiles"}
    assert set(printed["profiles"]) == {
        "cloud-fast",
        "hybrid",
        "local-gpu",
        "local-cpu",
    }

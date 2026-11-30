"""Voice test fixtures: hardware markers and local model discovery."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from kairo.voice.audio.frames import SAMPLE_RATE

_HW = {
    "needs_mic": "KAIRO_TEST_MIC",
    "needs_gpu": "KAIRO_TEST_GPU",
    "windows_only": "KAIRO_TEST_WINDOWS",
}


def pytest_collection_modifyitems(config, items):  # noqa: ANN001
    for item in items:
        if "tests/voice" not in str(item.fspath).replace("\\", "/"):
            continue
        for marker, env in _HW.items():
            if marker in item.keywords and not os.environ.get(env):
                item.add_marker(
                    pytest.mark.skip(reason=f"{marker}: set {env}=1 on the laptop")
                )


def model_file(name: str) -> Path:
    """Locate a real model for ``hub`` tests (``KAIRO_VOICE_MODELS`` dir)."""
    root = os.environ.get("KAIRO_VOICE_MODELS", "")
    path = Path(root) / name
    if not root or not path.is_file():
        pytest.skip(f"{name} not available (set KAIRO_VOICE_MODELS)")
    return path


def tone(
    ms: float, freq: float = 180.0, amp: float = 0.3, rate: int = SAMPLE_RATE
) -> np.ndarray:
    """Voiced-ish test signal: a harmonic tone with a little noise."""
    n = int(rate * ms / 1000)
    t = np.arange(n) / rate
    rng = np.random.default_rng(int(freq))
    x = sum(np.sin(2 * np.pi * freq * h * t) / h for h in range(1, 6))
    x = amp * x / np.max(np.abs(x)) + 0.01 * rng.standard_normal(n)
    return (np.clip(x, -1, 1) * 32767).astype(np.int16)


def silence(ms: float, rate: int = SAMPLE_RATE) -> np.ndarray:
    return np.zeros(int(rate * ms / 1000), np.int16)

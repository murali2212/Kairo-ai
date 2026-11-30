"""Owner voice identification (speaker verification).

Enrollment averages >= 3 L2-normalised embeddings into one owner vector,
stored locally as JSON. Verification is cosine similarity (clipped to 0..1)
against a threshold; the result fills ``Transcript.speaker_score`` and
``speaker_verified``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence, runtime_checkable

import numpy as np

from kairo.voice.audio.frames import SAMPLE_RATE, to_float32

MIN_ENROLL_SAMPLES = 3


@runtime_checkable
class SpeakerEmbedder(Protocol):
    name: str

    def embed(self, audio: np.ndarray) -> np.ndarray:
        """float32 16 kHz mono -> 1-D embedding."""


class SherpaEcapaEmbedder:
    """sherpa-onnx ``SpeakerEmbeddingExtractor`` with an ECAPA-TDNN model
    (e.g. 3D-Speaker / WeSpeaker ECAPA exports)."""

    def __init__(
        self,
        model_path: str | Path,
        *,
        num_threads: int = 1,
        provider: str = "cpu",
        extractor_factory: Callable[[str, int, str], Any] | None = None,
    ) -> None:
        self.name = f"ecapa:{Path(model_path).name}"
        factory = extractor_factory or _sherpa_extractor
        self._extractor = factory(str(model_path), num_threads, provider)

    def embed(self, audio: np.ndarray) -> np.ndarray:
        stream = self._extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, to_float32(np.asarray(audio)))
        stream.input_finished()
        return np.asarray(self._extractor.compute(stream), np.float32)


def _sherpa_extractor(path: str, threads: int, provider: str) -> Any:
    if not Path(path).is_file():
        raise FileNotFoundError(f"speaker embedding model not found: {path!r}")
    try:
        import sherpa_onnx
    except ImportError as exc:
        raise RuntimeError(
            "voice ID needs sherpa-onnx: pip install sherpa-onnx"
        ) from exc
    cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=path, num_threads=threads, provider=provider
    )
    return sherpa_onnx.SpeakerEmbeddingExtractor(cfg)


class FakeEmbedder:
    """Deterministic spectral "voiceprint" for tests: normalised log energy in
    48 bands (60-4000 Hz). Different pitches give clearly different vectors."""

    name = "fake-spectral"

    def embed(self, audio: np.ndarray) -> np.ndarray:
        x = to_float32(np.asarray(audio))
        if len(x) < 512:
            x = np.pad(x, (0, 512 - len(x)))
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
        freqs = np.fft.rfftfreq(len(x), 1.0 / SAMPLE_RATE)
        edges = np.geomspace(60.0, 4000.0, 49)
        bands = np.array(
            [
                spec[(freqs >= lo) & (freqs < hi)].sum()
                for lo, hi in zip(edges[:-1], edges[1:])
            ]
        )
        v = np.log1p(bands)
        return (v - v.mean()).astype(np.float32)


def normalize(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(normalize(a), normalize(b)))


@dataclass(slots=True)
class Enrollment:
    embedding: np.ndarray
    count: int
    model: str


class EnrollmentStore:
    """Owner voiceprint on local disk (never uploaded)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> Enrollment | None:
        if not self.path.is_file():
            return None
        data = json.loads(self.path.read_text("utf-8"))
        return Enrollment(
            np.asarray(data["embedding"], np.float32),
            int(data["count"]),
            str(data["model"]),
        )

    def save(self, embeddings: Sequence[np.ndarray], model: str) -> Enrollment:
        if len(embeddings) < MIN_ENROLL_SAMPLES:
            raise ValueError(f"enrollment needs at least {MIN_ENROLL_SAMPLES} samples")
        mean = normalize(
            np.mean([normalize(np.asarray(e, np.float32)) for e in embeddings], axis=0)
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "model": model,
            "count": len(embeddings),
            "embedding": mean.tolist(),
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), "utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:  # pragma: no cover - Windows ACLs
            pass
        os.replace(tmp, self.path)
        return Enrollment(mean.astype(np.float32), len(embeddings), model)

    def delete(self) -> bool:
        if self.path.is_file():
            self.path.unlink()
            return True
        return False


class SpeakerVerifier:
    def __init__(
        self,
        embedder: SpeakerEmbedder,
        store: EnrollmentStore,
        *,
        threshold: float = 0.5,
        min_audio_ms: float = 300.0,
    ) -> None:
        self.embedder = embedder
        self.store = store
        self.threshold = threshold
        self.min_audio_ms = min_audio_ms
        self._owner = store.load()
        if self._owner is not None and self._owner.model != embedder.name:
            self._owner = None  # enrolled with another model: re-enroll

    @property
    def enrolled(self) -> bool:
        return self._owner is not None

    def enroll(self, samples: Sequence[np.ndarray]) -> Enrollment:
        embs = [self.embedder.embed(s) for s in samples]
        self._owner = self.store.save(embs, self.embedder.name)
        return self._owner

    def score(self, audio: np.ndarray) -> float | None:
        """Owner similarity in 0..1, or None if not enrolled / too short."""
        if self._owner is None or 1000.0 * len(audio) / SAMPLE_RATE < self.min_audio_ms:
            return None
        return max(0.0, cosine(self.embedder.embed(audio), self._owner.embedding))

    def verify(self, audio: np.ndarray) -> tuple[float | None, bool]:
        s = self.score(audio)
        return s, s is not None and s >= self.threshold


__all__ = [
    "MIN_ENROLL_SAMPLES",
    "Enrollment",
    "EnrollmentStore",
    "FakeEmbedder",
    "SherpaEcapaEmbedder",
    "SpeakerEmbedder",
    "SpeakerVerifier",
    "cosine",
]

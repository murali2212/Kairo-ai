"""Local TTS with sherpa-onnx: Kokoro, Piper (VITS) and Kyutai Pocket TTS.

Kyutai's own ``pocket-tts`` pip package needs PyTorch; sherpa-onnx ships an
ONNX port (``OfflineTtsPocketModelConfig``) which is what this adapter uses.
Generation runs in a worker thread and streams samples through sherpa's
progress callback, so first audio arrives before the phrase is finished.
Word timings are estimated (sherpa gives none).
"""

from __future__ import annotations

import asyncio
import glob
import os
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from kairo.voice.audio.frames import to_int16
from kairo.voice.tts.base import ChunkStream
from kairo.voice.tts.phrase import PhraseSession
from kairo.voice.tts.timing import estimate_words

KINDS = ("kokoro", "piper", "pocket")


@dataclass(slots=True)
class SherpaTTSModel:
    kind: str  # kokoro | piper | pocket
    model_dir: str
    speaker_id: int = 0
    speed: float = 1.0
    provider: str = "cpu"
    num_threads: int = 2
    reference_wav: str = ""  # pocket: voice to clone

    def file(self, *patterns: str, required: bool = True) -> str:
        for pat in patterns:
            hits = sorted(glob.glob(os.path.join(self.model_dir, pat)))
            if hits:
                return hits[0]
        if required:
            raise FileNotFoundError(
                f"{self.kind}: no {patterns[0]} in {self.model_dir!r}"
            )
        return ""


def build_tts(m: SherpaTTSModel, sherpa: Any = None) -> Any:
    if sherpa is None:
        try:
            import sherpa_onnx as sherpa
        except ImportError as exc:
            raise RuntimeError(
                "local TTS needs sherpa-onnx: pip install sherpa-onnx"
            ) from exc
    model_cfg = sherpa.OfflineTtsModelConfig()
    model_cfg.num_threads = m.num_threads
    model_cfg.provider = m.provider
    data_dir = os.path.join(m.model_dir, "espeak-ng-data")
    data_dir = data_dir if os.path.isdir(data_dir) else ""
    if m.kind == "kokoro":
        model_cfg.kokoro = sherpa.OfflineTtsKokoroModelConfig(
            model=m.file("model*.onnx", "*.onnx"),
            voices=m.file("voices.bin"),
            tokens=m.file("tokens.txt"),
            data_dir=data_dir,
        )
    elif m.kind == "piper":
        model_cfg.vits = sherpa.OfflineTtsVitsModelConfig(
            model=m.file("*.onnx"), tokens=m.file("tokens.txt"), data_dir=data_dir
        )
    elif m.kind == "pocket":
        model_cfg.pocket = sherpa.OfflineTtsPocketModelConfig(
            lm_flow=m.file("lm_flow*.onnx"),
            lm_main=m.file("lm_main*.onnx"),
            encoder=m.file("encoder*.onnx"),
            decoder=m.file("decoder*.onnx"),
            text_conditioner=m.file("text_conditioner*.onnx"),
            vocab_json=m.file("vocab*.json"),
            token_scores_json=m.file("token_scores*.json"),
        )
    else:
        raise ValueError(f"unknown sherpa TTS kind {m.kind!r}")
    return sherpa.OfflineTts(sherpa.OfflineTtsConfig(model=model_cfg))


class SherpaTTS:
    def __init__(
        self,
        model: SherpaTTSModel,
        *,
        tts_factory: Callable[[SherpaTTSModel], Any] = build_tts,
        reference_loader: Callable[[str], tuple[np.ndarray, int]] | None = None,
    ) -> None:
        self.model = model
        self.name = f"sherpa:{model.kind}"
        self._factory = tts_factory
        self._reference_loader = reference_loader
        self._tts: Any = None
        self.sample_rate = 24000 if model.kind != "piper" else 22050

    @property
    def voice_key(self) -> str:
        m = self.model
        base = os.path.basename(m.model_dir)
        return f"{self.name}:{base}:{m.speaker_id}:{m.reference_wav}"

    def engine(self) -> Any:
        if self._tts is None:
            self._tts = self._factory(self.model)
            self.sample_rate = int(self._tts.sample_rate)
        return self._tts

    def _generate(self, text: str, on_samples: Callable[[np.ndarray], int]) -> Any:
        tts = self.engine()

        def callback(samples: Any, _progress: float) -> int:
            return on_samples(np.asarray(samples, dtype=np.float32))

        if self.model.kind == "pocket" and self.model.reference_wav:
            import sherpa_onnx

            from kairo.voice.audio.wav import read_wav

            load = self._reference_loader or read_wav
            ref, rate = load(self.model.reference_wav)
            cfg = sherpa_onnx.GenerationConfig()
            cfg.reference_audio = (ref.astype(np.float32) / 32768.0).tolist()
            cfg.reference_sample_rate = rate
            cfg.speed = self.model.speed
            return tts.generate(text, cfg, callback=callback)
        return tts.generate(
            text, sid=self.model.speaker_id, speed=self.model.speed, callback=callback
        )

    async def _synth(self, text: str, stream: ChunkStream) -> None:
        loop = asyncio.get_running_loop()
        cancelled = False
        got: list[np.ndarray] = []
        offset = stream.offset_ms(self.sample_rate)

        def on_samples(samples: np.ndarray) -> int:
            pcm = to_int16(samples)
            got.append(pcm)
            loop.call_soon_threadsafe(stream.audio, pcm, self.sample_rate)
            return 0 if cancelled or stream.ended else 1

        try:
            result = await asyncio.to_thread(self._generate, text, on_samples)
        except asyncio.CancelledError:
            cancelled = True
            raise
        await asyncio.sleep(0)  # let queued call_soon_threadsafe audio land first
        if not got and result is not None and len(result.samples):
            pcm = to_int16(np.asarray(result.samples, np.float32))
            got.append(pcm)
            stream.audio(pcm, self.sample_rate)
        if got:
            stream.words(
                estimate_words(text, np.concatenate(got), self.sample_rate, offset),
                self.sample_rate,
            )

    async def open(self) -> PhraseSession:
        self.engine()
        return PhraseSession(self._synth)


__all__ = ["KINDS", "SherpaTTS", "SherpaTTSModel", "build_tts"]

"""Local STT with sherpa-onnx (lazy import).

* Streaming transducers / CTC (``OnlineRecognizer``): Zipformer, and NeMo
  streaming models (Parakeet realtime, Nemotron Speech Streaming) exported for
  sherpa-onnx. True partials while you speak.
* Offline Moonshine v1/v2 (``OfflineRecognizer``): decodes the turn buffer
  periodically for partials and once at the end for the final.

Model directories follow the sherpa-onnx release layouts; file names are
resolved by glob. The NeMo streaming ``model_type`` differs between exports,
so it is configurable (unverified against every release).
"""

from __future__ import annotations

import asyncio
import glob
import os
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Sequence

import numpy as np

from kairo.assistant.contracts import Word
from kairo.voice.audio.frames import SAMPLE_RATE, AudioFrame
from kairo.voice.clock import Clock, RealClock
from kairo.voice.stt.base import ResultStream, STTError, spread_words
from kairo.voice.stt.buffered import BufferedSession, duration_ms

STREAMING_KINDS = ("zipformer", "parakeet", "nemotron", "nemo-ctc")
OFFLINE_KINDS = ("moonshine", "moonshine-v2")


@dataclass(slots=True)
class SherpaSTTModel:
    kind: str  # zipformer | parakeet | nemotron | nemo-ctc | moonshine | moonshine-v2
    model_dir: str
    provider: str = "cpu"  # cpu | cuda | directml
    num_threads: int = 2
    model_type: str = ""  # transducer model_type passed to sherpa-onnx (NeMo exports)
    prefer_int8: bool = True

    @property
    def streaming(self) -> bool:
        return self.kind in STREAMING_KINDS

    def file(self, *patterns: str) -> str:
        for pat in patterns:
            hits = sorted(glob.glob(os.path.join(self.model_dir, pat)))
            if self.prefer_int8:
                hits.sort(key=lambda p: "int8" not in os.path.basename(p))
            if hits:
                return hits[0]
        raise FileNotFoundError(f"{self.kind}: no {patterns[0]} in {self.model_dir!r}")


def _sherpa() -> Any:
    try:
        import sherpa_onnx
    except ImportError as exc:
        raise RuntimeError(
            "local STT needs sherpa-onnx: pip install sherpa-onnx"
        ) from exc
    return sherpa_onnx


def build_recognizer(m: SherpaSTTModel, sherpa: Any = None) -> Any:
    """Create the sherpa-onnx recognizer for ``m`` (loads ONNX files)."""
    so = sherpa or _sherpa()
    common = {"num_threads": m.num_threads, "provider": m.provider}
    tokens = m.file("tokens.txt", "*tokens*.txt")
    if m.kind in ("zipformer", "parakeet", "nemotron"):
        kw: dict[str, Any] = dict(common, sample_rate=SAMPLE_RATE, feature_dim=80)
        if m.model_type:
            kw["model_type"] = m.model_type
        return so.OnlineRecognizer.from_transducer(
            tokens=tokens,
            encoder=m.file("encoder*.onnx"),
            decoder=m.file("decoder*.onnx"),
            joiner=m.file("joiner*.onnx"),
            **kw,
        )
    if m.kind == "nemo-ctc":
        return so.OnlineRecognizer.from_nemo_ctc(
            tokens=tokens, model=m.file("model*.onnx"), **common
        )
    if m.kind == "moonshine":
        return so.OfflineRecognizer.from_moonshine(
            preprocessor=m.file("preprocess*.onnx"),
            encoder=m.file("encode*.onnx"),
            uncached_decoder=m.file("uncached_decode*.onnx"),
            cached_decoder=m.file("cached_decode*.onnx"),
            tokens=tokens,
            **common,
        )
    if m.kind == "moonshine-v2":
        return so.OfflineRecognizer.from_moonshine_v2(
            encoder=m.file("encoder*.onnx"),
            decoder=m.file("decoder*.onnx"),
            tokens=tokens,
            **common,
        )
    raise ValueError(f"unknown sherpa STT kind {m.kind!r}")


def tokens_to_words(
    tokens: Sequence[str], times_s: Sequence[float], end_ms: float
) -> list[Word]:
    """Group BPE tokens ("▁hel", "lo") with start times into words."""
    words: list[Word] = []
    cur, start = "", 0.0
    for i, (tok, t) in enumerate(zip(tokens, times_s)):
        new_word = tok.startswith(("▁", " ")) or i == 0
        piece = tok.replace("▁", " ").strip()
        if new_word and cur:
            words.append(Word(cur, start, 1000.0 * t))
            cur = ""
        if not cur:
            start = 1000.0 * t
        cur += piece
    if cur:
        words.append(Word(cur, start, max(start, end_ms)))
    return words


class SherpaStreamingSTT:
    """sherpa-onnx ``OnlineRecognizer`` provider."""

    streaming = True

    def __init__(
        self,
        model: SherpaSTTModel,
        *,
        clock: Clock | None = None,
        recognizer_factory: Callable[[SherpaSTTModel], Any] = build_recognizer,
    ) -> None:
        self.model = model
        self.name = f"sherpa:{model.kind}"
        self._clock = clock or RealClock()
        self._factory = recognizer_factory
        self._recognizer: Any = None

    def recognizer(self) -> Any:
        if self._recognizer is None:
            self._recognizer = self._factory(self.model)
        return self._recognizer

    async def open(self, *, turn_id: str, t0_ms: float) -> SherpaStreamingSession:
        rec = self.recognizer()
        return SherpaStreamingSession(rec, rec.create_stream(), turn_id, t0_ms)


class SherpaStreamingSession:
    TAIL_PAD_S = 0.3

    def __init__(
        self, recognizer: Any, stream: Any, turn_id: str, t0_ms: float
    ) -> None:
        self._rec = recognizer
        self._stream = stream
        self._t0 = t0_ms
        self._results = ResultStream(turn_id)
        self._fed_ms = 0.0
        self._lock = asyncio.Lock()
        self._done = False

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._results.__aiter__()

    def _decode_ready(self) -> None:
        while self._rec.is_ready(self._stream):
            self._rec.decode_stream(self._stream)

    def _hypothesis(self) -> tuple[str, list[Word]]:
        result = self._rec.get_result(self._stream)
        text = result if isinstance(result, str) else getattr(result, "text", "")
        text = text.strip()
        words: list[Word] = []
        get_all = getattr(self._rec, "get_result_all", None)
        if get_all is not None:
            full = get_all(self._stream)
            toks, ts = (
                list(getattr(full, "tokens", [])),
                list(getattr(full, "timestamps", [])),
            )
            if toks and len(toks) == len(ts):
                words = tokens_to_words(toks, ts, self._fed_ms)
        if not words:
            words = spread_words(text, 0.0, self._fed_ms)
        return text, [
            Word(w.text, w.start_ms + self._t0, w.end_ms + self._t0) for w in words
        ]

    async def feed(self, frame: AudioFrame) -> None:
        if self._done:
            return
        self._stream.accept_waveform(SAMPLE_RATE, frame.as_float())
        self._fed_ms += frame.duration_ms
        if self._rec.is_ready(self._stream) and not self._lock.locked():
            async with self._lock:
                try:
                    await asyncio.to_thread(self._decode_ready)
                    text, words = self._hypothesis()
                except Exception as exc:
                    self._results.fail(STTError(f"sherpa decode failed: {exc}"))
                    return
            self._results.partial(text, words)

    async def finish(self) -> None:
        if self._done:
            return
        self._done = True
        tail = np.zeros(int(SAMPLE_RATE * self.TAIL_PAD_S), np.float32)
        async with self._lock:
            try:
                self._stream.accept_waveform(SAMPLE_RATE, tail)
                self._stream.input_finished()
                await asyncio.to_thread(self._decode_ready)
                text, words = self._hypothesis()
            except Exception as exc:
                self._results.fail(STTError(f"sherpa decode failed: {exc}"))
                return
        self._results.final(text, words)

    async def close(self) -> None:
        self._done = True
        self._results.end()


class SherpaOfflineSTT:
    """Moonshine (v1/v2) via sherpa-onnx ``OfflineRecognizer``."""

    streaming = False

    def __init__(
        self,
        model: SherpaSTTModel,
        *,
        clock: Clock | None = None,
        partial_interval_ms: float = 600.0,
        recognizer_factory: Callable[[SherpaSTTModel], Any] = build_recognizer,
    ) -> None:
        self.model = model
        self.name = f"sherpa:{model.kind}"
        self._clock = clock or RealClock()
        self._interval = partial_interval_ms
        self._factory = recognizer_factory
        self._recognizer: Any = None

    def _decode_sync(self, audio: np.ndarray) -> tuple[str, list[Word]]:
        if self._recognizer is None:
            self._recognizer = self._factory(self.model)
        stream = self._recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, audio)
        self._recognizer.decode_stream(stream)
        text = str(stream.result.text).strip()
        return text, spread_words(text, 0.0, duration_ms(audio))

    async def transcribe(self, audio: np.ndarray) -> tuple[str, list[Word]]:
        if len(audio) == 0:
            return "", []
        return await asyncio.to_thread(self._decode_sync, audio)

    async def open(self, *, turn_id: str, t0_ms: float) -> BufferedSession:
        return BufferedSession(
            self.transcribe,
            turn_id=turn_id,
            t0_ms=t0_ms,
            clock=self._clock,
            partial_interval_ms=self._interval,
        )


def sherpa_stt(
    model: SherpaSTTModel, **kw: Any
) -> SherpaStreamingSTT | SherpaOfflineSTT:
    if model.streaming:
        return SherpaStreamingSTT(model, **kw)
    return SherpaOfflineSTT(model, **kw)


__all__ = [
    "OFFLINE_KINDS",
    "STREAMING_KINDS",
    "SherpaOfflineSTT",
    "SherpaSTTModel",
    "SherpaStreamingSTT",
    "build_recognizer",
    "sherpa_stt",
    "tokens_to_words",
]

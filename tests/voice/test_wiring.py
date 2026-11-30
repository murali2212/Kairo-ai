# ruff: noqa: E501
"""Real-mode assembly, local model wiring and caches (all offline)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from kairo.assistant.contracts import Word
from kairo.voice import build_voice
from kairo.voice.audio.io import FakeAudioSink, FakeAudioSource
from kairo.voice.build import fake_verifier
from kairo.voice.clips import ClipCache, is_cacheable
from kairo.voice.clock import VirtualClock
from kairo.voice.stt.sherpa import SherpaSTTModel, build_recognizer
from kairo.voice.transport import (
    FakeWebSocket,
    TransportClosed,
    _WebsocketsAdapter,
    fake_connector,
)
from kairo.voice.tts.base import TTSChunk
from kairo.voice.tts.sherpa import SherpaTTSModel, build_tts

from .conftest import tone


def test_build_real_cloud_profile_with_injected_io(tmp_path) -> None:  # noqa: ANN001
    clock = VirtualClock()
    sockets: list[FakeWebSocket] = []
    engine = build_voice(
        profile="auto",
        config={"aec": "gate", "vad": "energy", "clips_dir": str(tmp_path / "clips")},
        keys={"deepgram": "k1", "elevenlabs": "k2"},
        clock=clock,
        source=FakeAudioSource(np.zeros(0, np.int16), clock),
        sink=FakeAudioSink(clock),
        connect=fake_connector(sockets, FakeWebSocket),
    )
    assert engine.profiles.current.name == "cloud-fast"
    assert type(engine.profiles.stt()).__name__ == "DeepgramSTT"
    assert type(engine.profiles.tts()).__name__ == "ElevenLabsTTS"
    assert engine.wake is None and engine.verifier is None
    assert engine.aec.name == "gate"


def test_build_real_without_any_profile_raises() -> None:
    clock = VirtualClock()
    with pytest.raises(RuntimeError, match="no voice profile"):
        build_voice(
            keys={"none": "x"}, clock=clock, source=FakeAudioSource(np.zeros(0, np.int16), clock),
            sink=FakeAudioSink(clock), config={"aec": "none"},
        )  # fmt: skip


def test_build_real_wake_and_voice_id_need_model_files(tmp_path) -> None:  # noqa: ANN001
    clock = VirtualClock()
    with pytest.raises(FileNotFoundError):
        build_voice(
            config={"wake_model": str(tmp_path / "missing.onnx"), "aec": "none"},
            keys={"deepgram": "k", "elevenlabs": "k"}, clock=clock,
            source=FakeAudioSource(np.zeros(0, np.int16), clock), sink=FakeAudioSink(clock),
        )  # fmt: skip


def test_fake_verifier_sets_transcript_speaker_fields(tmp_path) -> None:  # noqa: ANN001
    v = fake_verifier(tmp_path / "owner.json")
    v.enroll([tone(1000, 140)] * 3)
    engine = build_voice(fake=True, verifier=v)
    assert engine.verifier is v and v.enrolled


class FakeSherpa:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

        def rec(name: str):  # noqa: ANN202
            return lambda **kw: self.calls.append((name, kw)) or name

        self.OnlineRecognizer = SimpleNamespace(
            from_transducer=rec("online_transducer"),
            from_nemo_ctc=rec("online_nemo_ctc"),
        )
        self.OfflineRecognizer = SimpleNamespace(
            from_moonshine=rec("moonshine"), from_moonshine_v2=rec("moonshine_v2")
        )

        class Cfg(SimpleNamespace):
            def __init__(self, **kw):  # noqa: ANN003
                super().__init__(**kw)

        self.OfflineTtsModelConfig = Cfg
        self.OfflineTtsKokoroModelConfig = Cfg
        self.OfflineTtsVitsModelConfig = Cfg
        self.OfflineTtsPocketModelConfig = Cfg
        self.OfflineTtsConfig = Cfg
        self.OfflineTts = lambda cfg: SimpleNamespace(config=cfg, sample_rate=24000)


def _touch(d, *names: str) -> str:  # noqa: ANN001
    for n in names:
        (d / n).write_bytes(b"")
    return str(d)


@pytest.mark.parametrize(
    ("kind", "files", "factory"),
    [
        ("zipformer", ["tokens.txt", "encoder.onnx", "decoder.onnx", "joiner.onnx"], "online_transducer"),
        ("nemotron", ["tokens.txt", "encoder.onnx", "decoder.onnx", "joiner.onnx"], "online_transducer"),
        ("nemo-ctc", ["tokens.txt", "model.onnx"], "online_nemo_ctc"),
        ("moonshine", ["tokens.txt", "preprocess.onnx", "encode.int8.onnx",
                       "uncached_decode.int8.onnx", "cached_decode.int8.onnx"], "moonshine"),
        ("moonshine-v2", ["tokens.txt", "encoder.onnx", "decoder.onnx"], "moonshine_v2"),
    ],
)  # fmt: skip
def test_build_recognizer_passes_model_files(tmp_path, kind, files, factory) -> None:  # noqa: ANN001
    d = _touch(tmp_path, *files)
    sherpa = FakeSherpa()
    model = SherpaSTTModel(
        kind=kind,
        model_dir=d,
        model_type="nemo_transducer" if kind == "nemotron" else "",
    )
    assert build_recognizer(model, sherpa) == factory
    name, kw = sherpa.calls[0]
    assert kw["tokens"].endswith("tokens.txt") and kw["provider"] == "cpu"
    if kind == "nemotron":
        assert kw["model_type"] == "nemo_transducer"
    with pytest.raises(ValueError):
        build_recognizer(SherpaSTTModel(kind="nope", model_dir=d), sherpa)


@pytest.mark.parametrize(
    ("kind", "files", "field"),
    [
        ("kokoro", ["model.onnx", "voices.bin", "tokens.txt"], "kokoro"),
        ("piper", ["en_US-amy.onnx", "tokens.txt"], "vits"),
        ("pocket", ["lm_flow.onnx", "lm_main.onnx", "encoder.onnx", "decoder.onnx",
                    "text_conditioner.onnx", "vocab.json", "token_scores.json"], "pocket"),
    ],
)  # fmt: skip
def test_build_tts_configures_model(tmp_path, kind, files, field) -> None:  # noqa: ANN001
    d = _touch(tmp_path, *files)
    (tmp_path / "espeak-ng-data").mkdir()
    tts = build_tts(SherpaTTSModel(kind=kind, model_dir=d), FakeSherpa())
    cfg = getattr(tts.config.model, field)
    assert all(
        str(tmp_path) in str(v) for v in vars(cfg).values() if isinstance(v, str) and v
    )
    with pytest.raises(ValueError):
        build_tts(SherpaTTSModel(kind="nope", model_dir=d), FakeSherpa())


def test_clip_cache_disk_roundtrip_and_eviction(tmp_path) -> None:  # noqa: ANN001
    cache = ClipCache(tmp_path, max_memory=1)
    clip = TTSChunk(tone(200, rate=24000), 24000, (Word("Done.", 0, 200),))
    cache.put("v1", "Done.", clip)
    cache.put("v1", "On it.", clip)  # evicts "Done." from memory
    fresh = ClipCache(tmp_path)
    got = fresh.get("v1", "Done.")
    assert got is not None and np.array_equal(got.audio, clip.audio)
    assert got.words == clip.words and fresh.hits == 1
    assert fresh.get("v2", "Done.") is None and fresh.misses == 1  # other voice
    assert is_cacheable("Opening Visual Studio Code.") and not is_cacheable(
        "Opening a b c d e f g."
    )


@pytest.mark.asyncio
async def test_websockets_adapter_maps_close_errors() -> None:
    class Closed(Exception):
        pass

    class WS:
        async def send(self, data):  # noqa: ANN001, ANN202
            raise Closed("bye")

        async def recv(self):  # noqa: ANN202
            raise Closed("bye")

        async def close(self) -> None:
            self.closed = True

    ws = WS()
    a = _WebsocketsAdapter(ws, Closed)
    with pytest.raises(TransportClosed):
        await a.send("x")
    with pytest.raises(TransportClosed):
        await a.recv()
    await a.close()
    assert ws.closed

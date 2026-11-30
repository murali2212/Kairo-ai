# ruff: noqa: E501
"""Unit tests for the voice building blocks."""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from kairo.assistant.contracts import Word
from kairo.voice.aec import NullEchoCanceller, ReferenceGate, make_echo_canceller
from kairo.voice.audio.frames import AudioFrame, level_from_rms, resample, split_frames
from kairo.voice.audio.io import FakeAudioSink, FakeAudioSource
from kairo.voice.audio.wav import decode_wav, encode_wav
from kairo.voice.barge_in import BargeInTracker, classify
from kairo.voice.clock import JumpClock, VirtualClock
from kairo.voice.config import BargeInConfig, TurnConfig, VoiceConfig
from kairo.voice.latency import LatencyTracker, percentile
from kairo.voice.mel import log_mel
from kairo.voice.playback import PlaybackQueue
from kairo.voice.profiles import DEFAULT_PROFILES, ProfileManager, apply_overrides
from kairo.voice.providers import ProviderFactory
from kairo.voice.secrets import mapping_lookup
from kairo.voice.tts.base import TTSChunk
from kairo.voice.tts.timing import CharAligner, estimate_words
from kairo.voice.turn import HeuristicTurn, SmartTurnModel, TurnDetector
from kairo.voice.vad import EnergyVAD, SileroVAD, make_vad
from kairo.voice.voice_id import EnrollmentStore, FakeEmbedder, SpeakerVerifier
from kairo.voice.wake import FakeWakeWord, OpenWakeWordDetector

from .conftest import model_file, silence, tone


def frames_of(x: np.ndarray, t0: float = 0.0) -> list[AudioFrame]:
    return [AudioFrame(b, 16000, t0 + 20 * i) for i, b in enumerate(split_frames(x))]


# --------------------------------------------------------------- clock / audio
@pytest.mark.asyncio
async def test_virtual_clock_wakes_sleepers_in_order() -> None:
    clock = VirtualClock()
    woke: list[tuple[str, float]] = []

    async def sleeper(name: str, ms: float) -> None:
        await clock.sleep(ms)
        woke.append((name, clock.now_ms()))

    tasks = [
        asyncio.ensure_future(sleeper("b", 50)),
        asyncio.ensure_future(sleeper("a", 30)),
    ]
    await clock.settle()
    assert clock.pending_sleepers == 2
    await clock.advance(40)
    assert woke == [("a", 30.0)] and clock.now_ms() == 40.0
    await clock.advance_to(100)
    assert woke[-1] == ("b", 50.0)
    await asyncio.gather(*tasks)
    j = JumpClock()
    await j.sleep(500)
    assert j.now_ms() == 500.0


def test_wav_roundtrip_and_resample() -> None:
    x = tone(100)
    y, rate = decode_wav(encode_wav(x, 16000))
    assert rate == 16000 and np.array_equal(x, y)
    up = resample(x, 16000, 24000)
    assert up.dtype == np.int16 and abs(len(up) - 2400) <= 1
    assert level_from_rms(0.0) == 0.0 and level_from_rms(1.0) == 1.0


@pytest.mark.asyncio
async def test_fake_sink_models_device_buffer_and_flush() -> None:
    clock = VirtualClock()
    sink = FakeAudioSink(clock, sample_rate=1000)
    sink.write(np.ones(100, np.int16))  # 100 ms
    sink.write(np.ones(100, np.int16))
    assert sink.buffered_ms() == 200
    await clock.advance(150)
    dropped = sink.flush()
    assert dropped == 50 and sink.audio_end_ms() == 150 and sink.played_samples() == 150


@pytest.mark.asyncio
async def test_fake_source_mixes_echo_from_sink() -> None:
    clock = VirtualClock()
    sink = FakeAudioSink(clock, sample_rate=16000)
    sink.write(tone(200))
    src = FakeAudioSource(silence(200), clock, echo_sink=sink, echo_gain=0.5)
    got = [f async for f in src.frames()]
    assert len(got) == 10 and got[3].rms() > 0.05 and clock.now_ms() == 200


# ------------------------------------------------------------------------ AEC
def _echo_run(
    aec, far: np.ndarray, near_extra: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray]:  # noqa: ANN001
    delay = 640  # 40 ms
    h = np.zeros(400)
    h[0], h[120], h[300] = 0.5, 0.2, 0.1
    echo = np.convolve(far.astype(np.float64), h)[: len(far)]
    echo = np.concatenate([np.zeros(delay), echo])[: len(far)]
    mic = echo + (near_extra if near_extra is not None else 0)
    mic16 = np.clip(mic, -32768, 32767).astype(np.int16)
    out = []
    for i, (f_far, f_mic) in enumerate(zip(split_frames(far), split_frames(mic16))):
        aec.push_far(f_far, 16000)
        out.append(aec.process(AudioFrame(f_mic, 16000, 20.0 * i)).samples)
    return mic16, np.concatenate(out)


def _db(x: np.ndarray) -> float:
    return 10 * np.log10(np.mean(x.astype(np.float64) ** 2) + 1e-9)


def _speechy(seconds: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(16000 * seconds)
    t = np.arange(n) / 16000
    return (
        rng.standard_normal(n) * 6000 * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t))
    ).astype(np.int16)


def test_webrtc_aec_removes_linear_echo() -> None:
    pytest.importorskip("livekit")
    aec = make_echo_canceller("webrtc")
    mic, out = _echo_run(aec, _speechy(4.0))
    erle = _db(mic[32000:]) - _db(out[32000:])
    assert erle > 20.0  # measured ~35-40 dB on this synthetic path
    aec.clear_far()
    aec.reset()


def test_reference_gate_ducks_echo_but_passes_louder_owner() -> None:
    gate = ReferenceGate()
    far = _speechy(3.0)
    mic, out = _echo_run(gate, far)
    assert _db(mic[16000:]) - _db(out[16000:]) > 15.0  # echo-only frames ducked
    gate.reset()
    owner = np.zeros(len(far))
    owner[32000:] = tone(1000, amp=0.9).astype(np.float64)
    mic, out = _echo_run(gate, far, owner)
    tail = slice(32000 + 1600, 48000)
    assert _db(out[tail]) > _db(mic[tail]) - 1.0  # double talk passes through
    assert NullEchoCanceller().process(AudioFrame(tone(20))).rms() > 0
    with pytest.raises(ValueError):
        make_echo_canceller("magic")


# ------------------------------------------------------------------- VAD/wake
def test_energy_vad_tracks_noise_floor() -> None:
    vad = EnergyVAD()
    rng = np.random.default_rng(0)
    noise = (rng.standard_normal(16000) * 30).astype(np.int16)
    probs = [vad.process(f) for f in frames_of(noise)]
    assert max(probs[10:]) < 0.5
    speech = [vad.process(f) for f in frames_of(tone(200))]
    assert min(speech) == 1.0
    vad.reset()
    assert vad.noise_floor_dbfs == -60.0
    assert isinstance(make_vad("auto"), EnergyVAD)
    with pytest.raises(FileNotFoundError):
        make_vad("silero", silero_model="/missing.onnx")


def test_silero_vad_windowing_with_fake_session() -> None:
    calls: list[tuple] = []

    class Session:
        def run(self, _out, feeds):  # noqa: ANN001, ANN201
            calls.append((feeds["input"].shape, feeds["state"].shape, int(feeds["sr"])))
            return np.array([[0.9]], np.float32), feeds["state"] + 1

    vad = SileroVAD("x.onnx", session_factory=lambda p: Session())
    probs = [vad.process(f) for f in frames_of(tone(100))]
    assert len(calls) == 3  # 1600 samples -> 3 windows of 512
    assert calls[0] == ((1, 576), (2, 1, 128), 16000)
    assert probs[0] == 0.0 and probs[-1] == pytest.approx(0.9)


@pytest.mark.hub
def test_silero_vad_real_model() -> None:
    pytest.importorskip("onnxruntime")
    vad = SileroVAD(model_file("silero_vad.onnx"))
    assert max(vad.process(f) for f in frames_of(silence(500))) < 0.2


def test_openwakeword_adapter_with_fake_model() -> None:
    seen: dict = {}

    class Model:
        def __init__(self, **kw):  # noqa: ANN003
            seen.update(kw)
            self.n = 0

        def predict(self, chunk: np.ndarray) -> dict:
            assert len(chunk) == 1280
            self.n += 1
            return {"hey_kairo": 0.9 if self.n == 3 else 0.1}

        def reset(self) -> None:
            self.n = 0

    det = OpenWakeWordDetector("hey_kairo.onnx", model_factory=Model)
    hits = [det.process(f) for f in frames_of(silence(1000))]
    assert (
        seen["wakeword_models"] == ["hey_kairo.onnx"]
        and seen["inference_framework"] == "onnx"
    )
    assert hits.count(True) == 1 and hits.index(True) == 11  # 3rd 80 ms chunk
    det.reset()
    with pytest.raises(FileNotFoundError):
        OpenWakeWordDetector("/missing.onnx")
    fake = FakeWakeWord([40])
    assert [fake.process(f) for f in frames_of(silence(100))] == [
        False,
        False,
        True,
        False,
        False,
    ]
    fake.trigger()
    assert fake.process(AudioFrame(silence(20), 16000, 999))


# ---------------------------------------------------------------------- turns
def test_heuristic_required_silence() -> None:
    h = HeuristicTurn(TurnConfig())
    assert h.required_silence_ms("Open Chrome.") == 300
    assert h.required_silence_ms("open chrome and") == 1500
    assert h.required_silence_ms("so um") == 1500
    assert h.required_silence_ms("open chrome") == 700
    assert h.required_silence_ms("wait,") == 1500


def test_turn_detector_signals_once_per_pause() -> None:
    det = TurnDetector(TurnConfig())
    sigs = [det.update(True, 20, "open chrome") for _ in range(10)]
    assert sigs == [None] * 10
    out = [det.update(False, 20, "open chrome") for _ in range(40)]
    kinds = [(i * 20 + 20, s.kind) for i, s in enumerate(out) if s]
    assert kinds == [(440, "speculative"), (700, "final")]  # p > 0.6 then 700 ms


def test_turn_detector_with_model() -> None:
    class M:
        def __init__(self, p: float) -> None:
            self.p = p

        def predict(self, audio: np.ndarray) -> float:
            return self.p

    done = TurnDetector(TurnConfig(), model=M(0.9))
    done.update(True, 20, "x")
    sigs = [done.update(False, 20, "x", lambda: np.zeros(10)) for _ in range(12)]
    assert [s.kind for s in sigs if s] == ["final"] and sigs[9].source == "model"
    unsure = TurnDetector(TurnConfig(), model=M(0.3))
    unsure.update(True, 20, "x")
    sigs = [unsure.update(False, 20, "x", lambda: np.zeros(10)) for _ in range(100)]
    finals = [i for i, s in enumerate(sigs) if s and s.kind == "final"]
    assert finals == [89]  # incomplete_timeout 1800 ms
    assert unsure.force_final().kind == "final"


def test_log_mel_shape_and_range() -> None:
    feats = log_mel(np.random.default_rng(0).standard_normal(16000).astype(np.float32))
    assert feats.shape == (80, 800) and feats.dtype == np.float32
    assert feats.max() <= 1.6 and feats.min() >= feats.max() - 2.01


@pytest.mark.hub
def test_smart_turn_real_model() -> None:
    pytest.importorskip("onnxruntime")
    m = SmartTurnModel(model_file("smart-turn-v3.2-cpu.onnx"))
    p = m.predict(np.zeros(16000, np.float32))
    assert 0.0 <= p <= 1.0


def test_smart_turn_feeds_features() -> None:
    shapes = []

    class S:
        def run(self, _o, feeds):  # noqa: ANN001, ANN201
            shapes.append(feeds["input_features"].shape)
            return [np.array([[0.7]], np.float32)]

    assert SmartTurnModel("m.onnx", session_factory=lambda p: S()).predict(
        np.zeros(100)
    ) == pytest.approx(0.7)
    assert shapes == [(1, 80, 800)]
    with pytest.raises(FileNotFoundError):
        SmartTurnModel("/missing.onnx")


# ------------------------------------------------------------------ barge-in
def test_classify_matrix() -> None:
    assert classify("") == "empty"
    assert classify("Stop!") == "hard" and classify("no, wait") == "hard"
    assert (
        classify("Mm-hmm.") == "backchannel"
        and classify("yeah yeah okay") == "backchannel"
    )
    assert classify("yeah but open chrome") == "content"


def test_tracker_waits_for_transcript_grace() -> None:
    tr = BargeInTracker(BargeInConfig(), 0.0)
    for i in range(13):
        tr.on_frame(True, 20, 20.0 * (i + 1))
    assert tr.threshold_ms == 260.0
    assert tr.decide(260.0).action == "wait"
    assert tr.decide(380.0).action == "interrupt"
    tr.on_text("hello")
    assert tr.decide(270.0, owner_ok=False).action == "ignore"


# ---------------------------------------------------------------- playback
@pytest.mark.asyncio
async def test_playback_spoken_text_uses_word_midpoints() -> None:
    clock = VirtualClock()
    sink = FakeAudioSink(clock, sample_rate=1000)
    pb = PlaybackQueue(sink, clock, lead_ms=40)
    words = tuple(
        Word(w, i * 100.0, i * 100.0 + 100) for i, w in enumerate("a b c d".split())
    )
    pb.enqueue(TTSChunk(np.ones(400, np.int16), 1000, words))
    pb.end_input()
    task = asyncio.ensure_future(pb.play())
    await clock.settle()
    await clock.advance(140)
    assert pb.spoken_text() == "a"  # 140 ms played: midpoint of b is 150
    played = pb.stop()
    assert played == 140 and pb.spoken_text() == "a"
    await task
    assert sink.audio_end_ms() == 140


def test_char_aligner_and_estimates() -> None:
    al = CharAligner()
    assert al.add(list("ab c"), [0, 10, 20, 30], [10, 10, 10, 10], 0) == (
        Word("ab", 0, 20),
    )
    assert al.flush() == (Word("c", 30, 40),)
    audio = np.concatenate(
        [np.zeros(240, np.int16), tone(400, rate=24000), np.zeros(240, np.int16)]
    )
    est = estimate_words("one three", audio, 24000, offset_ms=1000)
    assert est[0].start_ms == pytest.approx(1010) and est[-1].end_ms == pytest.approx(
        1410
    )


# ------------------------------------------------------------------ voice ID
def test_voice_id_enrollment_and_threshold(tmp_path) -> None:  # noqa: ANN001
    store = EnrollmentStore(tmp_path / "owner.json")
    v = SpeakerVerifier(FakeEmbedder(), store, threshold=0.8)
    assert not v.enrolled and v.score(tone(1000)) is None
    with pytest.raises(ValueError):
        v.enroll([tone(1000, 140)])
    v.enroll([tone(1000, f) for f in (138, 140, 142)])
    owner_score, owner_ok = v.verify(tone(800, 140))
    other_score, other_ok = v.verify(tone(800, 260))
    assert owner_ok and owner_score >= 0.8
    assert not other_ok and other_score < 0.8
    assert v.score(tone(100, 140)) is None  # too short to judge
    again = SpeakerVerifier(FakeEmbedder(), store, threshold=0.8)
    assert again.enrolled and store.load().count == 3
    assert store.delete() and not store.delete()


# ---------------------------------------------------- config/profiles/latency
def test_config_from_mapping() -> None:
    cfg = VoiceConfig.from_mapping(
        {"profile": "local-cpu", "barge_in": False, "cloud-fast": {"tts": "cartesia"},
         "turn": {"short-silence-ms": 250}, "wake_word": "hey kairo"}
    )  # fmt: skip
    assert cfg.profile == "local-cpu" and not cfg.barge_in.enabled
    assert (
        cfg.profiles["cloud-fast"] == {"tts": "cartesia"}
        and cfg.turn.short_silence_ms == 250
    )
    assert cfg.extra == {"wake_word": "hey kairo"}
    with pytest.raises(ValueError):
        VoiceConfig.from_mapping({"mode": "shout"})
    with pytest.raises(ValueError):
        VoiceConfig.from_mapping({"turn": {"nope": 1}})


def test_profile_manager_auto_and_fallback_skips_same_provider() -> None:
    profiles = apply_overrides(DEFAULT_PROFILES, {"cloud-fast": {"tts": "cartesia"}})
    changes = []
    avail = {"cloud-fast": True, "hybrid": True, "local-gpu": False, "local-cpu": True}
    pm = ProfileManager(
        profiles, lambda n: f"stt:{n}", lambda n: f"tts:{n}",
        available=lambda p: (avail[p.name], "x"), on_change=lambda *a: changes.append(a),
    )  # fmt: skip
    assert pm.current.name == "cloud-fast" and pm.tts() == "tts:cartesia"
    assert not pm.report_error("stt", RuntimeError("boom"))
    assert pm.report_latency("stt", 10) is False  # success resets the count
    pm.report_error("stt", RuntimeError("boom"))
    assert pm.report_error("stt", RuntimeError("boom"))  # second in a row
    assert pm.current.name == "hybrid" and changes[0][:2] == ("cloud-fast", "hybrid")
    # hybrid and local-gpu share... local-gpu unavailable, so local-cpu next
    pm.report_error("stt", RuntimeError("x"))
    pm.report_error("stt", RuntimeError("x"))
    assert pm.current.name == "local-cpu"
    assert pm.report_error("tts", RuntimeError("x")) is False
    assert pm.report_error("tts", RuntimeError("x")) is False  # nothing left
    with pytest.raises(RuntimeError):
        ProfileManager(profiles, str, str, available=lambda p: (False, "no"))


def test_provider_factory_availability_and_builds() -> None:
    cfg = VoiceConfig()
    f = ProviderFactory(
        cfg,
        clock=JumpClock(),
        secrets=mapping_lookup({"deepgram": "k", "elevenlabs": "k"}),
        gpu=lambda: False,
    )
    assert f.available(DEFAULT_PROFILES["cloud-fast"]) == (True, "")
    assert f.available(DEFAULT_PROFILES["local-gpu"])[0] is False
    ok, why = f.available(DEFAULT_PROFILES["local-cpu"])
    import importlib.util

    # Without sherpa-onnx the profile is unavailable for that reason; with it,
    # for want of a configured model directory.
    expected = "model_dir" if importlib.util.find_spec("sherpa_onnx") else "sherpa-onnx"
    assert not ok and expected in why
    assert type(f.stt("deepgram")).__name__ == "DeepgramSTT"
    assert type(f.tts("elevenlabs")).__name__ == "ElevenLabsTTS"
    assert type(f.tts("cartesia")).__name__ == "CartesiaTTS"
    assert type(f.tts("openai")).__name__ == "OpenAITTS"
    assert type(f.stt("openai")).__name__ == "OpenAISTT"
    with pytest.raises(ValueError):
        f.stt("nope")
    with pytest.raises(ValueError):
        f.tts("nope")


def test_latency_percentiles() -> None:
    lt = LatencyTracker()
    seen = []
    lt.on_record(lambda s, ms: seen.append(s))
    for v in range(1, 101):
        lt.record("x", v)
    assert lt.summary()["x"] == {"n": 100, "p50": 50.0, "p95": 95.0}
    assert np.isnan(percentile([], 50)) and seen.count("x") == 100


@pytest.mark.needs_mic
@pytest.mark.asyncio
async def test_real_microphone_delivers_frames() -> None:
    from kairo.voice.audio.devices import SoundDeviceSource

    src = SoundDeviceSource()
    n = 0
    async for f in src.frames():
        assert len(f.samples) == 320
        n += 1
        if n == 10:
            break
    await src.close()


@pytest.mark.needs_gpu
def test_gpu_provider_present() -> None:
    from kairo.voice.providers import gpu_available

    assert gpu_available()

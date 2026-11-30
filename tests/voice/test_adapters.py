# ruff: noqa: E501  (protocol fixtures are easier to check on one line)
"""Provider adapters against fake transports: exact request formats, parsing,
timing and error paths. No network."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import numpy as np
import pytest

from kairo.voice.audio.frames import AudioFrame
from kairo.voice.clock import JumpClock
from kairo.voice.secrets import MissingKey, mapping_lookup
from kairo.voice.stt.base import STTError
from kairo.voice.stt.batch import SpeechBackendSTT
from kairo.voice.stt.deepgram import DeepgramSTT
from kairo.voice.stt.openai import OpenAISTT
from kairo.voice.stt.sherpa import (
    SherpaOfflineSTT,
    SherpaStreamingSTT,
    SherpaSTTModel,
    tokens_to_words,
)
from kairo.voice.transport import FakeWebSocket, fake_connector
from kairo.voice.tts.base import TTSError
from kairo.voice.tts.cartesia import CartesiaTTS
from kairo.voice.tts.elevenlabs import ElevenLabsTTS
from kairo.voice.tts.openai import OpenAITTS
from kairo.voice.tts.sherpa import SherpaTTS, SherpaTTSModel

KEYS = mapping_lookup(
    {
        "deepgram": "dg-key",
        "elevenlabs": "el-key",
        "cartesia": "ca-key",
        "openai": "oa-key",
    }
)


def frame(t: float = 0.0, amp: float = 0.2) -> AudioFrame:
    return AudioFrame((np.ones(320) * amp * 32767).astype(np.int16), 16000, t)


async def collect(session):  # noqa: ANN001, ANN201
    return [x async for x in session]


# --------------------------------------------------------------------- Deepgram
def _dg_results(text: str, words, final: bool) -> dict:  # noqa: ANN001
    return {
        "type": "Results",
        "is_final": final,
        "channel": {
            "alternatives": [
                {
                    "transcript": text,
                    "confidence": 0.9,
                    "words": [
                        {"word": w.lower(), "punctuated_word": w, "start": s, "end": e,
                         "confidence": 0.95}
                        for w, s, e in words
                    ],
                }
            ]
        },
    }  # fmt: skip


@pytest.mark.asyncio
async def test_deepgram_protocol_and_results() -> None:
    sockets: list[FakeWebSocket] = []

    async def server(ws: FakeWebSocket, msg: str | bytes) -> None:
        if isinstance(msg, bytes) and len(ws.sent_bytes) == 1:
            ws.push(_dg_results("open", [("open", 0.1, 0.4)], False))
        if isinstance(msg, bytes) and len(ws.sent_bytes) == 2:
            ws.push(
                _dg_results(
                    "Open Spotify.", [("Open", 0.1, 0.4), ("Spotify.", 0.5, 0.9)], True
                )
            )
        if msg == json.dumps({"type": "CloseStream"}):
            ws.push({"type": "Metadata", "request_id": "x"})

    stt = DeepgramSTT(
        secrets=KEYS, connect=fake_connector(sockets, lambda: FakeWebSocket(server)),
        clock=JumpClock(),
    )  # fmt: skip
    session = await stt.open(turn_id="turn_1", t0_ms=1000.0)
    ws = sockets[0]
    url = urlparse(ws.url)
    assert (url.scheme, url.netloc, url.path) == (
        "wss",
        "api.deepgram.com",
        "/v1/listen",
    )
    assert parse_qs(url.query) == {
        "model": ["nova-3"], "language": ["en"], "encoding": ["linear16"],
        "sample_rate": ["16000"], "channels": ["1"], "interim_results": ["true"],
        "punctuate": ["true"], "smart_format": ["true"], "endpointing": ["300"],
        "keyterm": ["Kairo"],
    }  # fmt: skip
    assert ws.headers == {"Authorization": "Token dg-key"}
    await session.feed(frame())
    await session.feed(frame())
    await session.finish()
    out = await collect(session)
    assert ws.sent_bytes[0] == frame().samples.tobytes()  # raw linear16
    assert ws.sent_json == [{"type": "CloseStream"}]
    assert [(t.text, t.is_final) for t in out] == [
        ("open", False),
        ("Open Spotify.", False),
        ("Open Spotify.", True),
    ]
    final = out[-1]
    assert [(w.text, w.start_ms, w.end_ms) for w in final.words] == [
        ("Open", 1100.0, 1400.0),
        ("Spotify.", 1500.0, 1900.0),
    ]
    assert final.confidence == pytest.approx(0.9)


@pytest.mark.asyncio
async def test_deepgram_errors_and_missing_key() -> None:
    sockets: list[FakeWebSocket] = []
    stt = DeepgramSTT(
        secrets=KEYS, connect=fake_connector(sockets, FakeWebSocket), clock=JumpClock()
    )
    session = await stt.open(turn_id="t", t0_ms=0)
    sockets[0].server_close()  # dropped mid-turn
    with pytest.raises(STTError):
        await collect(session)
    with pytest.raises(MissingKey):
        await DeepgramSTT(secrets=mapping_lookup({}), clock=JumpClock()).open(
            turn_id="t", t0_ms=0
        )
    assert "dg-key" not in str(MissingKey("deepgram"))


@pytest.mark.asyncio
async def test_deepgram_final_timeout_uses_last_results() -> None:
    sockets: list[FakeWebSocket] = []

    async def server(ws: FakeWebSocket, msg: str | bytes) -> None:
        if isinstance(msg, bytes):
            ws.push(_dg_results("hello", [("hello", 0.0, 0.3)], False))

    stt = DeepgramSTT(
        secrets=KEYS, connect=fake_connector(sockets, lambda: FakeWebSocket(server)),
        clock=JumpClock(),
    )  # fmt: skip
    session = await stt.open(turn_id="t", t0_ms=0)
    await session.feed(frame())
    await session.finish()  # server never answers CloseStream
    out = await collect(session)
    assert out[-1].is_final and out[-1].text == "hello"


@pytest.mark.asyncio
async def test_deepgram_keepalive_while_idle() -> None:
    sockets: list[FakeWebSocket] = []
    clock = JumpClock()
    stt = DeepgramSTT(
        secrets=KEYS, connect=fake_connector(sockets, FakeWebSocket), clock=clock
    )
    session = await stt.open(turn_id="t", t0_ms=0)
    import asyncio

    for _ in range(5):
        await asyncio.sleep(0)
    assert {"type": "KeepAlive"} in sockets[0].sent_json
    await session.close()


# ------------------------------------------------------------------- ElevenLabs
def _pcm(n: int, value: int = 1000) -> bytes:
    return (np.ones(n, np.int16) * value).astype("<i2").tobytes()


@pytest.mark.asyncio
async def test_elevenlabs_stream_input_protocol_and_alignment() -> None:
    sockets: list[FakeWebSocket] = []

    async def server(ws: FakeWebSocket, msg: str | bytes) -> None:
        data = json.loads(msg)
        if data.get("flush"):
            # 100 ms of audio; chars of "Hi there" split across two chunks
            ws.push({
                "audio": base64.b64encode(_pcm(2400)).decode(),
                "alignment": {"chars": list("Hi th"), "charStartTimesMs": [0, 10, 20, 30, 40],
                              "charDurationsMs": [10, 10, 10, 10, 10]},
            })  # fmt: skip
            ws.push({
                "audio": base64.b64encode(_pcm(2400)).decode(),
                "alignment": {"chars": list("ere"), "charStartTimesMs": [0, 20, 40],
                              "charDurationsMs": [20, 20, 20]},
            })  # fmt: skip
        if data == {"text": ""}:
            ws.push({"isFinal": True})

    tts = ElevenLabsTTS(
        voice_id="voice123", secrets=KEYS,
        connect=fake_connector(sockets, lambda: FakeWebSocket(server)),
    )  # fmt: skip
    session = await tts.open()
    await session.send_text("Hi there")
    await session.end_input()
    chunks = await collect(session)
    ws = sockets[0]
    url = urlparse(ws.url)
    assert url.path == "/v1/text-to-speech/voice123/stream-input"
    assert parse_qs(url.query) == {
        "model_id": ["eleven_flash_v2_5"], "output_format": ["pcm_24000"],
        "sync_alignment": ["true"],
    }  # fmt: skip
    assert ws.headers == {"xi-api-key": "el-key"}
    assert ws.sent_json == [
        {
            "text": " ",
            "voice_settings": {"stability": 0.5, "similarity_boost": 0.8, "speed": 1.0},
        },
        {"text": "Hi there ", "flush": True},
        {"text": ""},
    ]
    audio = np.concatenate([c.audio for c in chunks])
    assert len(audio) == 4800 and audio[0] == 1000
    words = [w for c in chunks for w in c.words]
    # second chunk timings are offset by the 100 ms of audio before it
    assert [(w.text, w.start_ms, w.end_ms) for w in words] == [
        ("Hi", 0.0, 20.0),
        ("there", 30.0, 160.0),
    ]


@pytest.mark.asyncio
async def test_elevenlabs_error_message_fails_session() -> None:
    sockets: list[FakeWebSocket] = []

    async def server(ws: FakeWebSocket, msg: str | bytes) -> None:
        if json.loads(msg).get("flush"):
            ws.push({"error": "quota_exceeded", "message": "quota"})

    tts = ElevenLabsTTS(
        secrets=KEYS, connect=fake_connector(sockets, lambda: FakeWebSocket(server))
    )
    session = await tts.open()
    await session.send_text("hello")
    with pytest.raises(TTSError, match="quota"):
        await collect(session)
    with pytest.raises(ValueError):
        ElevenLabsTTS(sample_rate=8000)


# --------------------------------------------------------------------- Cartesia
@pytest.mark.asyncio
async def test_cartesia_websocket_protocol() -> None:
    sockets: list[FakeWebSocket] = []

    async def server(ws: FakeWebSocket, msg: str | bytes) -> None:
        data = json.loads(msg)
        if data.get("transcript"):
            ws.push({"type": "chunk", "data": base64.b64encode(_pcm(480)).decode(),
                     "done": False, "context_id": data["context_id"]})  # fmt: skip
            ws.push({"type": "timestamps", "context_id": data["context_id"],
                     "word_timestamps": {"words": ["Hello"], "start": [0.0], "end": [0.25]}})  # fmt: skip
        elif data.get("continue") is False:
            ws.push({"type": "done", "done": True, "context_id": data["context_id"]})

    tts = CartesiaTTS(voice_id="v1", secrets=KEYS,
                      connect=fake_connector(sockets, lambda: FakeWebSocket(server)))  # fmt: skip
    session = await tts.open()
    await session.send_text("Hello")
    await session.end_input()
    chunks = await collect(session)
    ws = sockets[0]
    assert ws.url == "wss://api.cartesia.ai/tts/websocket"
    assert ws.headers == {"X-API-Key": "ca-key", "Cartesia-Version": "2025-04-16"}
    first, last = ws.sent_json
    ctx = first["context_id"]
    assert first == {
        "model_id": "sonic-2", "transcript": "Hello ", "voice": {"mode": "id", "id": "v1"},
        "language": "en", "context_id": ctx,
        "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": 24000},
        "add_timestamps": True, "continue": True,
    }  # fmt: skip
    assert (
        last["transcript"] == ""
        and last["continue"] is False
        and last["context_id"] == ctx
    )
    assert sum(len(c.audio) for c in chunks) == 480
    assert [(w.text, w.start_ms, w.end_ms) for c in chunks for w in c.words] == [
        ("Hello", 0.0, 250.0)
    ]
    # cancelling mid-generation stops that context
    session2 = await tts.open()
    await session2.send_text("Long reply")
    await session2.cancel()
    ctx2 = sockets[1].sent_json[0]["context_id"]
    assert sockets[1].sent_json[-1] == {"context_id": ctx2, "cancel": True}


# ----------------------------------------------------------------------- OpenAI
@pytest.mark.asyncio
async def test_openai_tts_http_streaming() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        pcm = (np.sin(np.arange(4800) / 5) * 8000).astype("<i2").tobytes()
        return httpx.Response(200, content=pcm[:1001] + pcm[1001:])  # odd split

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tts = OpenAITTS(secrets=KEYS, client=client, voice="nova")
    session = await tts.open()
    await session.send_text("Hello world")
    await session.end_input()
    chunks = await collect(session)
    req = seen[0]
    assert (req.method, str(req.url)) == (
        "POST",
        "https://api.openai.com/v1/audio/speech",
    )
    assert req.headers["authorization"] == "Bearer oa-key"
    assert json.loads(req.content) == {
        "model": "gpt-4o-mini-tts", "input": "Hello world", "voice": "nova",
        "response_format": "pcm",
    }  # fmt: skip
    assert sum(len(c.audio) for c in chunks) == 4800
    words = [w.text for c in chunks for w in c.words]
    assert words == ["Hello", "world"]


@pytest.mark.asyncio
async def test_openai_tts_http_error() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(401))
    )
    session = await OpenAITTS(secrets=KEYS, client=client).open()
    await session.send_text("hi")
    await session.end_input()
    with pytest.raises(TTSError, match="401"):
        await collect(session)


@pytest.mark.asyncio
async def test_openai_stt_request_and_word_timestamps() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={
            "text": "Open Chrome.",
            "words": [{"word": "Open", "start": 0.0, "end": 0.3},
                      {"word": "Chrome", "start": 0.35, "end": 0.8}],
        })  # fmt: skip

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    stt = OpenAISTT(secrets=KEYS, client=client, clock=JumpClock())
    session = await stt.open(turn_id="t", t0_ms=500.0)
    for i in range(10):
        await session.feed(frame(i * 20.0))
    await session.finish()
    out = await collect(session)
    body = seen[0].content
    assert str(seen[0].url) == "https://api.openai.com/v1/audio/transcriptions"
    for field, value in [("model", b"whisper-1"), ("response_format", b"verbose_json"),
                         ("timestamp_granularities[]", b"word"), ("prompt", b"Kairo")]:  # fmt: skip
        assert b'name="' + field.encode() + b'"\r\n\r\n' + value in body
    assert b'filename="audio.wav"' in body and b"RIFF" in body
    assert [(t.text, t.is_final) for t in out] == [("Open Chrome.", True)]
    assert [(w.text, w.start_ms) for w in out[0].words] == [
        ("Open", 500.0),
        ("Chrome", 850.0),
    ]


@pytest.mark.asyncio
async def test_openai_stt_http_error_fails_session() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    )
    session = await OpenAISTT(secrets=KEYS, client=client, clock=JumpClock()).open(
        turn_id="t", t0_ms=0
    )
    await session.feed(frame())
    await session.finish()
    with pytest.raises(STTError):
        await collect(session)


# ------------------------------------------------------------- local / batch
class FakeBackend:
    backend_id = "faster-whisper"
    supports_hotwords = True

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def transcribe(self, audio: bytes, **kw):  # noqa: ANN003, ANN201
        self.calls.append({"riff": audio[:4], **kw})
        seg = SimpleNamespace(text=" hello world", start=0.0, end=1.0)
        return SimpleNamespace(text=" hello world", segments=[seg])


@pytest.mark.asyncio
async def test_batch_stt_wraps_platform_speech_backend() -> None:
    backend = FakeBackend()
    stt = SpeechBackendSTT(backend, clock=JumpClock())
    assert stt.name == "batch:faster-whisper"
    session = await stt.open(turn_id="t", t0_ms=100.0)
    await session.feed(frame())
    await session.finish()
    out = await collect(session)
    assert backend.calls == [
        {"riff": b"RIFF", "format": "wav", "language": "en", "hotwords": "Kairo"}
    ]
    assert out[0].text == "hello world" and out[0].is_final
    assert out[0].words[0].start_ms == 100.0 and out[0].words[
        -1
    ].end_ms == pytest.approx(1100.0)


class FakeOnline:
    """Mimics sherpa_onnx.OnlineRecognizer: decodes one chunk per 4 frames."""

    def __init__(self) -> None:
        self.text = ""
        self.fed = 0

    def create_stream(self):  # noqa: ANN201
        rec = self

        class S:
            def accept_waveform(self, rate: int, samples: np.ndarray) -> None:
                rec.fed += len(samples)

            def input_finished(self) -> None:
                rec.fed += 10_000

        return S()

    def is_ready(self, stream) -> bool:  # noqa: ANN001
        return self.fed >= 1280

    def decode_stream(self, stream) -> None:  # noqa: ANN001
        self.fed -= 1280
        self.text = (self.text + " hello").strip()

    def get_result(self, stream) -> str:  # noqa: ANN001
        return self.text

    def get_result_all(self, stream):  # noqa: ANN001, ANN201
        n = len(self.text.split())
        return SimpleNamespace(
            tokens=["▁hel", "lo"] * n, timestamps=[0.1 * i for i in range(2 * n)]
        )


@pytest.mark.asyncio
async def test_sherpa_streaming_partials_and_final() -> None:
    model = SherpaSTTModel(kind="zipformer", model_dir="/nonexistent")
    rec = FakeOnline()
    stt = SherpaStreamingSTT(model, recognizer_factory=lambda m: rec)
    session = await stt.open(turn_id="t", t0_ms=1000.0)
    for i in range(8):
        await session.feed(frame(i * 20.0))
    await session.finish()
    out = await collect(session)
    assert [t.is_final for t in out][-1] is True
    assert out[0].text == "hello" and not out[0].is_final
    assert [(w.text, w.start_ms) for w in out[-1].words][:2] == [
        ("hello", 1000.0),
        ("hello", 1200.0),
    ]


def test_tokens_to_words_and_model_files(tmp_path) -> None:  # noqa: ANN001
    words = tokens_to_words(["▁open", "▁spo", "ti", "fy"], [0.0, 0.5, 0.6, 0.7], 1000.0)
    assert [(w.text, w.start_ms, w.end_ms) for w in words] == [
        ("open", 0.0, 500.0),
        ("spotify", 500.0, 1000.0),
    ]
    (tmp_path / "encoder-epoch-99.onnx").write_bytes(b"")
    (tmp_path / "encoder-epoch-99.int8.onnx").write_bytes(b"")
    m = SherpaSTTModel(kind="zipformer", model_dir=str(tmp_path))
    assert m.file("encoder*.onnx").endswith("int8.onnx")
    with pytest.raises(FileNotFoundError):
        m.file("joiner*.onnx")


@pytest.mark.asyncio
async def test_sherpa_offline_moonshine_decodes_turn() -> None:
    class Rec:
        def create_stream(self):  # noqa: ANN201
            return SimpleNamespace(
                accept_waveform=lambda r, s: None,
                result=SimpleNamespace(text=" what time is it"),
            )

        def decode_stream(self, s) -> None:  # noqa: ANN001
            return None

    stt = SherpaOfflineSTT(
        SherpaSTTModel(kind="moonshine-v2", model_dir="/x"), recognizer_factory=lambda m: Rec(),
        clock=JumpClock(), partial_interval_ms=0,
    )  # fmt: skip
    session = await stt.open(turn_id="t", t0_ms=0)
    for i in range(25):
        await session.feed(frame(i * 20.0))
    await session.finish()
    out = await collect(session)
    assert [(t.text, t.is_final) for t in out] == [("what time is it", True)]
    assert out[0].words[-1].end_ms == pytest.approx(500.0)


@pytest.mark.asyncio
async def test_sherpa_tts_streams_callback_audio() -> None:
    class Engine:
        sample_rate = 24000

        def generate(self, text, sid=0, speed=1.0, callback=None):  # noqa: ANN001, ANN201
            for _ in range(3):
                callback(np.full(2400, 0.25, np.float32), 0.5)
            return SimpleNamespace(samples=np.zeros(0, np.float32), sample_rate=24000)

    tts = SherpaTTS(
        SherpaTTSModel(kind="kokoro", model_dir="/m"), tts_factory=lambda m: Engine()
    )
    session = await tts.open()
    await session.send_text("Hello local voice")
    await session.end_input()
    chunks = await collect(session)
    assert sum(len(c.audio) for c in chunks) == 7200
    assert [w.text for c in chunks for w in c.words] == ["Hello", "local", "voice"]
    assert tts.voice_key == "sherpa:kokoro:m:0:"

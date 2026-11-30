"""ElevenLabs streaming TTS over the ``stream-input`` WebSocket.

Protocol (https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-stream-input):
connect to ``wss://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream-input``
with ``model_id`` and ``output_format`` query parameters and the ``xi-api-key``
header; send ``{"text": " ", "voice_settings": ...}`` first, then text chunks
(ending in a space) with ``"flush": true``, and ``{"text": ""}`` to finish.
Replies carry base64 ``audio`` plus character ``alignment`` relative to that
audio chunk; ``{"isFinal": true}`` ends the stream.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Any, AsyncIterator, Mapping
from urllib.parse import urlencode

import numpy as np

from kairo.voice.secrets import SecretLookup, default_lookup, require
from kairo.voice.transport import (
    Connector,
    TransportClosed,
    WebSocketLike,
    websockets_connect,
)
from kairo.voice.tts.base import ChunkStream, TTSError
from kairo.voice.tts.timing import CharAligner

logger = logging.getLogger(__name__)

ELEVENLABS_WS = "wss://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream-input"
FLASH_V2_5 = "eleven_flash_v2_5"


class ElevenLabsTTS:
    name = "elevenlabs"

    def __init__(
        self,
        *,
        voice_id: str = "21m00Tcm4TlvDq8ikWAM",
        model_id: str = FLASH_V2_5,
        sample_rate: int = 24000,
        stability: float = 0.5,
        similarity_boost: float = 0.8,
        speed: float = 1.0,
        language_code: str = "",
        url: str = ELEVENLABS_WS,
        secrets: SecretLookup = default_lookup,
        connect: Connector = websockets_connect,
    ) -> None:
        if sample_rate not in (16000, 22050, 24000, 44100):
            raise ValueError(f"unsupported ElevenLabs PCM rate {sample_rate}")
        self.voice_id = voice_id
        self.model_id = model_id
        self.sample_rate = sample_rate
        self.voice_settings = {
            "stability": stability,
            "similarity_boost": similarity_boost,
            "speed": speed,
        }
        self.language_code = language_code
        self._url = url
        self._secrets = secrets
        self._connect = connect

    @property
    def voice_key(self) -> str:
        return f"elevenlabs:{self.model_id}:{self.voice_id}:{self.sample_rate}"

    def url(self) -> str:
        q: dict[str, Any] = {
            "model_id": self.model_id,
            "output_format": f"pcm_{self.sample_rate}",
            "sync_alignment": "true",
        }
        if self.language_code:
            q["language_code"] = self.language_code
        return f"{self._url.format(voice_id=self.voice_id)}?{urlencode(q)}"

    def _headers(self) -> Mapping[str, str]:
        return {"xi-api-key": require(self._secrets, "elevenlabs")}

    async def open(self) -> ElevenLabsSession:
        try:
            ws = await self._connect(self.url(), self._headers())
        except TransportClosed as exc:
            raise TTSError(f"elevenlabs connect failed: {exc}") from exc
        session = ElevenLabsSession(ws, self.sample_rate)
        await ws.send(json.dumps({"text": " ", "voice_settings": self.voice_settings}))
        session.start()
        return session


class ElevenLabsSession:
    def __init__(self, ws: WebSocketLike, sample_rate: int) -> None:
        self._ws = ws
        self._rate = sample_rate
        self._stream = ChunkStream()
        self._aligner = CharAligner()
        self._task: asyncio.Task[None] | None = None
        self._ended_input = False

    def start(self) -> None:
        self._task = asyncio.ensure_future(self._reader())

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._stream.__aiter__()

    async def send_text(self, text: str) -> None:
        if not text.strip() or self._ended_input:
            return
        try:
            await self._ws.send(json.dumps({"text": text.strip() + " ", "flush": True}))
        except TransportClosed as exc:
            self._stream.fail(TTSError(f"elevenlabs connection lost: {exc}"))

    async def end_input(self) -> None:
        if self._ended_input:
            return
        self._ended_input = True
        try:
            await self._ws.send(json.dumps({"text": ""}))
        except TransportClosed as exc:
            self._stream.fail(TTSError(f"elevenlabs connection lost: {exc}"))

    async def cancel(self) -> None:
        self._ended_input = True
        if self._task is not None:
            self._task.cancel()
        try:
            await self._ws.close()
        except Exception:
            logger.debug("elevenlabs close failed", exc_info=True)
        self._stream.end()

    async def _reader(self) -> None:
        try:
            while True:
                msg = json.loads(await self._ws.recv())
                if msg.get("error") or (msg.get("message") and not msg.get("audio")):
                    raise TTSError(
                        f"elevenlabs error: {msg.get('error') or msg.get('message')}"
                    )
                audio_b64 = msg.get("audio")
                if audio_b64:
                    offset = self._stream.offset_ms(self._rate)
                    pcm = np.frombuffer(
                        base64.b64decode(audio_b64), dtype="<i2"
                    ).astype(np.int16)
                    words = self._align(
                        msg.get("alignment") or msg.get("normalizedAlignment"), offset
                    )
                    self._stream.audio(pcm, self._rate, words)
                if msg.get("isFinal"):
                    break
        except TransportClosed:
            if not self._ended_input:
                self._stream.fail(TTSError("elevenlabs closed the stream"))
                return
        except TTSError as exc:
            self._stream.fail(exc)
            return
        except (ValueError, TypeError) as exc:
            self._stream.fail(TTSError(f"bad elevenlabs message: {exc}"))
            return
        self._stream.words(self._aligner.flush(), self._rate)
        self._stream.end()
        await self._ws.close()

    def _align(
        self, alignment: Mapping[str, Any] | None, offset_ms: float
    ) -> tuple[Any, ...]:
        if not alignment:
            return ()
        durs = (
            alignment.get("charDurationsMs") or alignment.get("charsDurationsMs") or []
        )
        return self._aligner.add(
            alignment.get("chars", []),
            alignment.get("charStartTimesMs", []),
            durs,
            offset_ms,
        )


__all__ = ["ELEVENLABS_WS", "FLASH_V2_5", "ElevenLabsSession", "ElevenLabsTTS"]

"""Cartesia Sonic streaming TTS over WebSocket.

Protocol (https://docs.cartesia.ai/api-reference/tts/websocket): connect to
``wss://api.cartesia.ai/tts/websocket`` with ``X-API-Key`` and
``Cartesia-Version`` headers. Each text chunk is a generation request on one
``context_id`` with ``"continue": true``; an empty transcript with
``"continue": false`` ends it. Replies: ``chunk`` (base64 PCM),
``timestamps`` (word start/end seconds from the context start), ``done``,
``error``. ``{"context_id", "cancel": true}`` stops generation.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Any, AsyncIterator, Mapping

import numpy as np

from kairo.assistant.contracts import Word, new_id
from kairo.voice.secrets import SecretLookup, default_lookup, require
from kairo.voice.transport import (
    Connector,
    TransportClosed,
    WebSocketLike,
    websockets_connect,
)
from kairo.voice.tts.base import ChunkStream, TTSError

logger = logging.getLogger(__name__)

CARTESIA_WS = "wss://api.cartesia.ai/tts/websocket"
CARTESIA_VERSION = "2025-04-16"


class CartesiaTTS:
    name = "cartesia"

    def __init__(
        self,
        *,
        voice_id: str = "a0e99841-438c-4a64-b679-ae501e7d6091",
        model_id: str = "sonic-2",
        sample_rate: int = 24000,
        language: str = "en",
        version: str = CARTESIA_VERSION,
        url: str = CARTESIA_WS,
        secrets: SecretLookup = default_lookup,
        connect: Connector = websockets_connect,
    ) -> None:
        self.voice_id = voice_id
        self.model_id = model_id
        self.sample_rate = sample_rate
        self.language = language
        self.version = version
        self._url = url
        self._secrets = secrets
        self._connect = connect

    @property
    def voice_key(self) -> str:
        return f"cartesia:{self.model_id}:{self.voice_id}:{self.sample_rate}"

    def _headers(self) -> Mapping[str, str]:
        return {
            "X-API-Key": require(self._secrets, "cartesia"),
            "Cartesia-Version": self.version,
        }

    def request(
        self, context_id: str, transcript: str, *, cont: bool
    ) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "transcript": transcript,
            "voice": {"mode": "id", "id": self.voice_id},
            "language": self.language,
            "context_id": context_id,
            "output_format": {
                "container": "raw",
                "encoding": "pcm_s16le",
                "sample_rate": self.sample_rate,
            },
            "add_timestamps": True,
            "continue": cont,
        }

    async def open(self) -> CartesiaSession:
        try:
            ws = await self._connect(self._url, self._headers())
        except TransportClosed as exc:
            raise TTSError(f"cartesia connect failed: {exc}") from exc
        s = CartesiaSession(self, ws, new_id("ctx_"))
        s.start()
        return s


class CartesiaSession:
    def __init__(
        self, provider: CartesiaTTS, ws: WebSocketLike, context_id: str
    ) -> None:
        self._p = provider
        self._ws = ws
        self.context_id = context_id
        self._stream = ChunkStream()
        self._task: asyncio.Task[None] | None = None
        self._ended_input = False

    def start(self) -> None:
        self._task = asyncio.ensure_future(self._reader())

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._stream.__aiter__()

    async def _send(self, msg: Mapping[str, Any]) -> None:
        try:
            await self._ws.send(json.dumps(msg))
        except TransportClosed as exc:
            self._stream.fail(TTSError(f"cartesia connection lost: {exc}"))

    async def send_text(self, text: str) -> None:
        if text.strip() and not self._ended_input:
            await self._send(
                self._p.request(self.context_id, text.strip() + " ", cont=True)
            )

    async def end_input(self) -> None:
        if not self._ended_input:
            self._ended_input = True
            await self._send(self._p.request(self.context_id, "", cont=False))

    async def cancel(self) -> None:
        self._ended_input = True
        try:
            await self._ws.send(
                json.dumps({"context_id": self.context_id, "cancel": True})
            )
            await self._ws.close()
        except Exception:
            logger.debug("cartesia cancel failed", exc_info=True)
        if self._task is not None:
            self._task.cancel()
        self._stream.end()

    async def _reader(self) -> None:
        rate = self._p.sample_rate
        try:
            while True:
                msg = json.loads(await self._ws.recv())
                kind = msg.get("type")
                if kind == "chunk":
                    pcm = np.frombuffer(
                        base64.b64decode(msg["data"]), dtype="<i2"
                    ).astype(np.int16)
                    self._stream.audio(pcm, rate)
                elif kind == "timestamps":
                    wt = msg.get("word_timestamps") or {}
                    words = tuple(
                        Word(w, 1000.0 * float(s), 1000.0 * float(e))
                        for w, s, e in zip(
                            wt.get("words", []), wt.get("start", []), wt.get("end", [])
                        )
                    )
                    self._stream.words(words, rate)
                elif kind == "done" or msg.get("done") is True:
                    break
                elif kind == "error":
                    raise TTSError(
                        f"cartesia error: {msg.get('error') or msg.get('title')}"
                    )
        except TransportClosed:
            if not self._ended_input:
                self._stream.fail(TTSError("cartesia closed the stream"))
                return
        except TTSError as exc:
            self._stream.fail(exc)
            return
        except (ValueError, KeyError, TypeError) as exc:
            self._stream.fail(TTSError(f"bad cartesia message: {exc}"))
            return
        self._stream.end()
        await self._ws.close()


__all__ = ["CARTESIA_VERSION", "CARTESIA_WS", "CartesiaSession", "CartesiaTTS"]

"""Deepgram live streaming STT over WebSocket.

Protocol (https://developers.deepgram.com/docs/live-streaming-audio):
``wss://api.deepgram.com/v1/listen?...`` with ``Authorization: Token <key>``;
binary linear16 audio frames; JSON control messages ``KeepAlive`` and
``CloseStream``; server sends ``Results`` (``is_final``/``speech_final``,
words with ``start``/``end`` in seconds), ``UtteranceEnd``, ``Metadata``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Mapping
from urllib.parse import urlencode

from kairo.assistant.contracts import Word
from kairo.voice.audio.frames import SAMPLE_RATE, AudioFrame, to_int16
from kairo.voice.clock import Clock, RealClock
from kairo.voice.secrets import SecretLookup, default_lookup, require
from kairo.voice.stt.base import ResultStream, STTError
from kairo.voice.transport import (
    Connector,
    TransportClosed,
    WebSocketLike,
    websockets_connect,
)

logger = logging.getLogger(__name__)

DEEPGRAM_URL = "wss://api.deepgram.com/v1/listen"


class DeepgramSTT:
    """Provider; one WebSocket per turn, pre-connected in the background
    (:meth:`prewarm`) so a turn never waits on the TLS handshake."""

    name = "deepgram"
    streaming = True

    def __init__(
        self,
        *,
        model: str = "nova-3",
        language: str = "en",
        keyterms: tuple[str, ...] = ("Kairo",),
        endpointing_ms: int = 300,
        url: str = DEEPGRAM_URL,
        secrets: SecretLookup = default_lookup,
        connect: Connector = websockets_connect,
        clock: Clock | None = None,
        keepalive_ms: float = 5000.0,
        finish_timeout_ms: float = 2000.0,
    ) -> None:
        self.model = model
        self.language = language
        self.keyterms = keyterms
        self.endpointing_ms = endpointing_ms
        self._url = url
        self._secrets = secrets
        self._connect = connect
        self._clock = clock or RealClock()
        self._keepalive_ms = keepalive_ms
        self._finish_timeout_ms = finish_timeout_ms
        self._spare: asyncio.Task[WebSocketLike] | None = None

    def query(self) -> dict[str, Any]:
        q: dict[str, Any] = {
            "model": self.model,
            "language": self.language,
            "encoding": "linear16",
            "sample_rate": SAMPLE_RATE,
            "channels": 1,
            "interim_results": "true",
            "punctuate": "true",
            "smart_format": "true",
            "endpointing": self.endpointing_ms,
        }
        return q

    def url(self) -> str:
        pairs = list(self.query().items()) + [("keyterm", k) for k in self.keyterms]
        return f"{self._url}?{urlencode(pairs)}"

    def _headers(self) -> Mapping[str, str]:
        return {"Authorization": f"Token {require(self._secrets, 'deepgram')}"}

    async def _dial(self) -> WebSocketLike:
        try:
            return await self._connect(self.url(), self._headers())
        except TransportClosed as exc:
            raise STTError(f"deepgram connect failed: {exc}") from exc

    def prewarm(self) -> None:
        if self._spare is None:
            self._spare = asyncio.ensure_future(self._dial())

    async def open(self, *, turn_id: str, t0_ms: float) -> DeepgramSession:
        if self._spare is not None:
            task, self._spare = self._spare, None
            ws = await task
        else:
            ws = await self._dial()
        session = DeepgramSession(
            ws, turn_id, t0_ms, self._clock, self._keepalive_ms, self._finish_timeout_ms
        )
        session.start()
        return session


class DeepgramSession:
    def __init__(
        self,
        ws: WebSocketLike,
        turn_id: str,
        t0_ms: float,
        clock: Clock,
        keepalive_ms: float,
        finish_timeout_ms: float,
    ) -> None:
        self._ws = ws
        self._t0 = t0_ms
        self._clock = clock
        self._keepalive_ms = keepalive_ms
        self._finish_timeout_ms = finish_timeout_ms
        self._results = ResultStream(turn_id)
        self._final_words: list[Word] = []
        self._final_text: list[str] = []
        self._interim_words: list[Word] = []
        self._interim_text = ""
        self._conf: list[float] = []
        self._tasks: list[asyncio.Task[None]] = []
        self._last_send = clock.now_ms()
        self._finishing = False

    def start(self) -> None:
        self._tasks.append(asyncio.ensure_future(self._reader()))
        self._tasks.append(asyncio.ensure_future(self._keepalive()))

    def __aiter__(self) -> Any:
        return self._results.__aiter__()

    async def feed(self, frame: AudioFrame) -> None:
        if self._finishing:
            return
        try:
            await self._ws.send(to_int16(frame.samples).tobytes())
        except TransportClosed as exc:
            self._results.fail(STTError(f"deepgram connection lost: {exc}"))
            return
        self._last_send = self._clock.now_ms()

    async def finish(self) -> None:
        if self._finishing:
            return
        self._finishing = True
        try:
            await self._ws.send(json.dumps({"type": "CloseStream"}))
        except TransportClosed:
            self._emit_final()
            return
        self._tasks.append(asyncio.ensure_future(self._finish_deadline()))

    async def _finish_deadline(self) -> None:
        await self._clock.sleep(self._finish_timeout_ms)
        if not self._results.final_sent:
            logger.warning("deepgram final timed out; using last results")
            self._emit_final()
            await self.close()

    async def close(self) -> None:
        self._finishing = True
        for t in self._tasks:
            if t is not asyncio.current_task():
                t.cancel()
        try:
            await self._ws.close()
        except Exception:
            logger.debug("deepgram close failed", exc_info=True)
        self._results.end()

    async def _keepalive(self) -> None:
        while not self._finishing:
            await self._clock.sleep(self._keepalive_ms)
            if (
                not self._finishing
                and self._clock.now_ms() - self._last_send >= self._keepalive_ms
            ):
                try:
                    await self._ws.send(json.dumps({"type": "KeepAlive"}))
                except TransportClosed:
                    return
                self._last_send = self._clock.now_ms()

    async def _reader(self) -> None:
        try:
            while True:
                raw = await self._ws.recv()
                msg = json.loads(raw)
                kind = msg.get("type")
                if kind == "Results":
                    self._on_results(msg)
                elif kind == "Metadata" and self._finishing:
                    break
                elif kind == "Error" or "err_code" in msg:
                    raise STTError(
                        "deepgram error: "
                        + str(msg.get("description") or msg.get("err_msg"))
                    )
        except TransportClosed:
            if not self._finishing:
                self._results.fail(STTError("deepgram closed the stream"))
                return
        except STTError as exc:
            self._results.fail(exc)
            return
        except (ValueError, KeyError, TypeError) as exc:
            self._results.fail(STTError(f"bad deepgram message: {exc}"))
            return
        self._emit_final()

    def _on_results(self, msg: Mapping[str, Any]) -> None:
        alts = msg.get("channel", {}).get("alternatives") or [{}]
        alt = alts[0]
        text = alt.get("transcript", "") or ""
        words = [
            Word(
                str(w.get("punctuated_word") or w.get("word", "")),
                self._t0 + 1000.0 * float(w.get("start", 0.0)),
                self._t0 + 1000.0 * float(w.get("end", 0.0)),
                float(w.get("confidence", 1.0)),
            )
            for w in alt.get("words", [])
        ]
        if msg.get("is_final"):
            if text:
                self._final_text.append(text)
                self._final_words.extend(words)
                self._conf.append(float(alt.get("confidence", 1.0)))
            self._interim_text, self._interim_words = "", []
        else:
            self._interim_text, self._interim_words = text, words
        full = " ".join(
            self._final_text + ([self._interim_text] if self._interim_text else [])
        )
        self._results.partial(full, self._final_words + self._interim_words)

    def _emit_final(self) -> None:
        text = " ".join(
            self._final_text + ([self._interim_text] if self._interim_text else [])
        )
        conf = sum(self._conf) / len(self._conf) if self._conf else 1.0
        self._results.final(
            text, self._final_words + self._interim_words, confidence=conf
        )


__all__ = ["DEEPGRAM_URL", "DeepgramSTT", "DeepgramSession"]

"""OpenAI transcription (non-streaming fallback) over HTTP.

``POST /v1/audio/transcriptions`` multipart: ``file``, ``model``,
``response_format=verbose_json`` and ``timestamp_granularities[]=word`` (word
timings are only returned by ``whisper-1``; other models get estimated
timings).
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from kairo.assistant.contracts import Word
from kairo.voice.audio.frames import SAMPLE_RATE
from kairo.voice.audio.wav import encode_wav
from kairo.voice.clock import Clock, RealClock
from kairo.voice.secrets import SecretLookup, default_lookup, require
from kairo.voice.stt.base import STTError, spread_words
from kairo.voice.stt.buffered import BufferedSession, duration_ms

OPENAI_BASE = "https://api.openai.com/v1"


class OpenAISTT:
    name = "openai"
    streaming = False

    def __init__(
        self,
        *,
        model: str = "whisper-1",
        language: str = "en",
        prompt: str = "Kairo",
        base_url: str = OPENAI_BASE,
        secrets: SecretLookup = default_lookup,
        client: Any = None,
        clock: Clock | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        self.model = model
        self.language = language
        self.prompt = prompt
        self._base = base_url.rstrip("/")
        self._secrets = secrets
        self._client = client
        self._clock = clock or RealClock()
        self._timeout = timeout_s

    def _http(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def transcribe(self, audio: np.ndarray) -> tuple[str, Sequence[Word]]:
        if len(audio) == 0:
            return "", []
        data: dict[str, Any] = {"model": self.model, "language": self.language}
        if self.prompt:
            data["prompt"] = self.prompt
        if self.model == "whisper-1":
            data["response_format"] = "verbose_json"
            data["timestamp_granularities[]"] = "word"
        else:
            data["response_format"] = "json"
        files = {"file": ("audio.wav", encode_wav(audio, SAMPLE_RATE), "audio/wav")}
        headers = {"Authorization": f"Bearer {require(self._secrets, 'openai')}"}
        resp = await self._http().post(
            f"{self._base}/audio/transcriptions",
            data=data,
            files=files,
            headers=headers,
        )
        if resp.status_code != 200:
            raise STTError(f"openai transcription failed: HTTP {resp.status_code}")
        body = resp.json()
        text = str(body.get("text", "")).strip()
        raw_words = body.get("words") or []
        if raw_words:
            words = [
                Word(
                    str(w["word"]), 1000.0 * float(w["start"]), 1000.0 * float(w["end"])
                )
                for w in raw_words
            ]
        else:
            words = spread_words(text, 0.0, duration_ms(audio))
        return text, words

    async def open(self, *, turn_id: str, t0_ms: float) -> BufferedSession:
        return BufferedSession(
            self.transcribe, turn_id=turn_id, t0_ms=t0_ms, clock=self._clock
        )


__all__ = ["OPENAI_BASE", "OpenAISTT"]

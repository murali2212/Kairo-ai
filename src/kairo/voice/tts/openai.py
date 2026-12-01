"""OpenAI TTS over HTTP streaming (``POST /v1/audio/speech``, ``pcm`` = raw
24 kHz 16-bit mono). One request per phrase; audio is forwarded as it streams
in, word timings are estimated after each phrase."""

from __future__ import annotations

from typing import Any

import numpy as np

from kairo.voice.secrets import SecretLookup, default_lookup, require
from kairo.voice.tts.base import ChunkStream, TTSError
from kairo.voice.tts.phrase import PhraseSession
from kairo.voice.tts.timing import estimate_words

OPENAI_BASE = "https://api.openai.com/v1"
OPENAI_PCM_RATE = 24000


class OpenAITTS:
    name = "openai"
    sample_rate = OPENAI_PCM_RATE

    def __init__(
        self,
        *,
        model: str = "gpt-4o-mini-tts",
        voice: str = "alloy",
        instructions: str = "",
        speed: float = 1.0,
        base_url: str = OPENAI_BASE,
        secrets: SecretLookup = default_lookup,
        client: Any = None,
        timeout_s: float = 20.0,
    ) -> None:
        self.model = model
        self.voice = voice
        self.instructions = instructions
        self.speed = speed
        self._base = base_url.rstrip("/")
        self._secrets = secrets
        self._client = client
        self._timeout = timeout_s

    @property
    def voice_key(self) -> str:
        return f"openai:{self.model}:{self.voice}"

    def _http(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    def body(self, text: str) -> dict[str, Any]:
        b: dict[str, Any] = {
            "model": self.model,
            "input": text,
            "voice": self.voice,
            "response_format": "pcm",
        }
        if self.speed != 1.0:
            b["speed"] = self.speed
        if self.instructions:
            b["instructions"] = self.instructions
        return b

    async def _synth(self, text: str, stream: ChunkStream) -> None:
        headers = {"Authorization": f"Bearer {require(self._secrets, 'openai')}"}
        offset = stream.offset_ms(self.sample_rate)
        pieces: list[np.ndarray] = []
        carry = b""
        async with self._http().stream(
            "POST", f"{self._base}/audio/speech", json=self.body(text), headers=headers
        ) as resp:
            if resp.status_code != 200:
                raise TTSError(f"openai speech failed: HTTP {resp.status_code}")
            async for data in resp.aiter_bytes():
                data = carry + data
                cut = len(data) - len(data) % 2
                carry = data[cut:]
                if cut:
                    pcm = np.frombuffer(data[:cut], dtype="<i2").astype(np.int16)
                    pieces.append(pcm)
                    stream.audio(pcm, self.sample_rate)
        if pieces:
            stream.words(
                estimate_words(text, np.concatenate(pieces), self.sample_rate, offset),
                self.sample_rate,
            )

    async def open(self) -> PhraseSession:
        return PhraseSession(self._synth)


__all__ = ["OPENAI_PCM_RATE", "OpenAITTS"]

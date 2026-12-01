"""Pre-rendered clips for common replies ("Done.", "On it.", "Opening {app}.").

Keyed by (voice, normalised text) so a voice change never plays the old
voice. Rendered clips are kept in memory and as WAV + JSON timings on disk.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from pathlib import Path
from typing import Iterable

import numpy as np

from kairo.assistant.contracts import Word
from kairo.voice.audio.wav import decode_wav, encode_wav
from kairo.voice.tts.base import TTSChunk, TTSProvider

TEMPLATES = (re.compile(r"^(Opening|Closing|Playing|Launching) [\w .'&+-]{1,40}\.$"),)
MAX_CLIP_WORDS = 6


def clip_key(voice_key: str, text: str) -> str:
    norm = " ".join(text.split())
    return hashlib.sha256(f"{voice_key}\x00{norm}".encode()).hexdigest()[:32]


def is_cacheable(text: str, common: Iterable[str] = ()) -> bool:
    t = " ".join(text.split())
    if t in set(common):
        return True
    return len(t.split()) <= MAX_CLIP_WORDS and any(p.match(t) for p in TEMPLATES)


class ClipCache:
    def __init__(
        self, directory: str | Path | None = None, *, max_memory: int = 128
    ) -> None:
        self.dir = Path(directory) if directory else None
        self._mem: OrderedDict[str, TTSChunk] = OrderedDict()
        self._max = max_memory
        self.hits = 0
        self.misses = 0

    def _paths(self, key: str) -> tuple[Path, Path]:
        assert self.dir is not None
        return self.dir / f"{key}.wav", self.dir / f"{key}.json"

    def get(self, voice_key: str, text: str) -> TTSChunk | None:
        key = clip_key(voice_key, text)
        chunk = self._mem.get(key)
        if chunk is None and self.dir is not None:
            wav, meta = self._paths(key)
            if wav.is_file() and meta.is_file():
                audio, rate = decode_wav(wav.read_bytes())
                words = tuple(
                    Word(w[0], w[1], w[2]) for w in json.loads(meta.read_text("utf-8"))
                )
                chunk = TTSChunk(audio, rate, words)
        if chunk is None:
            self.misses += 1
            return None
        self.hits += 1
        self._remember(key, chunk)
        return chunk

    def put(self, voice_key: str, text: str, chunk: TTSChunk) -> None:
        key = clip_key(voice_key, text)
        self._remember(key, chunk)
        if self.dir is not None:
            self.dir.mkdir(parents=True, exist_ok=True)
            wav, meta = self._paths(key)
            wav.write_bytes(encode_wav(chunk.audio, chunk.sample_rate))
            meta.write_text(
                json.dumps([[w.text, w.start_ms, w.end_ms] for w in chunk.words]),
                "utf-8",
            )

    def _remember(self, key: str, chunk: TTSChunk) -> None:
        self._mem[key] = chunk
        self._mem.move_to_end(key)
        while len(self._mem) > self._max:
            self._mem.popitem(last=False)

    async def render(self, provider: TTSProvider, text: str) -> TTSChunk:
        """Synthesise ``text`` fully and cache it."""
        session = await provider.open()
        await session.send_text(text)
        await session.end_input()
        audio: list[np.ndarray] = []
        words: list[Word] = []
        rate = provider.sample_rate
        async for chunk in session:
            rate = chunk.sample_rate
            audio.append(chunk.audio)
            words.extend(chunk.words)
        clip = TTSChunk(
            np.concatenate(audio) if audio else np.zeros(0, np.int16),
            rate,
            tuple(words),
        )
        self.put(provider.voice_key, text, clip)
        return clip

    async def prewarm(self, provider: TTSProvider, texts: Iterable[str]) -> int:
        made = 0
        for t in texts:
            if self.get(provider.voice_key, t) is None:
                await self.render(provider, t)
                made += 1
        return made


__all__ = ["MAX_CLIP_WORDS", "TEMPLATES", "ClipCache", "clip_key", "is_cacheable"]

"""Text stream -> phrases -> streaming TTS -> playback, with one fallback retry."""

from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator, Sequence

import numpy as np

from kairo.voice.chunker import PhraseChunker
from kairo.voice.clips import ClipCache, is_cacheable
from kairo.voice.clock import Clock
from kairo.voice.playback import PlaybackQueue
from kairo.voice.profiles import ProfileManager
from kairo.voice.tts.base import TTSChunk, TTSSession

logger = logging.getLogger(__name__)


class PhraseSynthesizer:
    def __init__(
        self,
        profiles: ProfileManager,
        clock: Clock,
        clips: ClipCache | None,
        common: Sequence[str],
    ) -> None:
        self._profiles = profiles
        self._clock = clock
        self._clips = clips
        self._common = tuple(common)

    async def run(self, pb: PlaybackQueue, text: AsyncIterator[str] | str) -> None:
        """Chunk the text stream into phrases and stream them through TTS.

        If the provider fails before any audio played, the profile manager is
        told and the phrases are replayed once on the (possibly new) provider.
        """
        chunker = PhraseChunker()
        tokens = _tokens(text)
        sent: list[str] = []
        cache = (
            isinstance(text, str)
            and self._clips is not None
            and is_cacheable(text, self._common)
        )
        collected: list[TTSChunk] = []
        tokens_done = False
        attempt = 0
        while True:
            provider = self._profiles.tts()
            session: TTSSession | None = None
            reader: asyncio.Task[None] | None = None
            timing: dict[str, float] = {}
            try:
                session = await provider.open()
                reader = asyncio.ensure_future(
                    self._read_tts(session, pb, timing, collected if cache else None)
                )
                for phrase in sent:
                    await self._send_phrase(session, phrase, timing)
                if not tokens_done:
                    async for token in tokens:
                        for phrase in chunker.push(token):
                            sent.append(phrase)
                            await self._send_phrase(session, phrase, timing)
                    for phrase in chunker.flush():
                        sent.append(phrase)
                        await self._send_phrase(session, phrase, timing)
                    tokens_done = True
                await session.end_input()
                await reader
                break
            except asyncio.CancelledError:
                await _cancel_tts(session, reader)
                raise
            except Exception as exc:
                await _cancel_tts(session, reader)
                self._profiles.report_error("tts", exc)
                if pb.started or attempt >= 1:
                    raise
                attempt += 1
        if cache and collected and not pb.stopped:
            assert self._clips is not None and isinstance(text, str)
            self._clips.put(provider.voice_key, text, _join(collected))

    async def _send_phrase(
        self, session: TTSSession, phrase: str, timing: dict[str, float]
    ) -> None:
        timing.setdefault("first_text", self._clock.now_ms())
        await session.send_text(phrase)

    async def _read_tts(
        self,
        session: TTSSession,
        pb: PlaybackQueue,
        timing: dict[str, float],
        collected: list[TTSChunk] | None,
    ) -> None:
        async for chunk in session:
            if len(chunk.audio) and "first_audio" not in timing:
                timing["first_audio"] = self._clock.now_ms()
                if "first_text" in timing:
                    elapsed = timing["first_audio"] - timing["first_text"]
                    self._profiles.report_latency("tts", elapsed)
            pb.enqueue(chunk)
            if collected is not None:
                collected.append(chunk)


async def _tokens(text: AsyncIterator[str] | str) -> AsyncIterator[str]:
    if isinstance(text, str):
        yield text
        return
    async for tok in text:
        yield tok


async def _cancel_tts(
    session: TTSSession | None, reader: asyncio.Task[None] | None
) -> None:
    if reader is not None:
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
    if session is not None:
        try:
            await session.cancel()
        except Exception:
            logger.debug("TTS cancel failed", exc_info=True)


def _join(chunks: list[TTSChunk]) -> TTSChunk:
    rate = chunks[0].sample_rate
    audio = np.concatenate([c.audio for c in chunks])
    words = tuple(w for c in chunks for w in c.words)
    return TTSChunk(audio, rate, words)


__all__ = ["PhraseSynthesizer"]

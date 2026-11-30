"""Session for providers that synthesise one phrase per request."""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Awaitable, Callable

from kairo.voice.tts.base import ChunkStream, TTSError

# synth(phrase, stream) emits audio (and words) for one phrase into ``stream``
PhraseSynth = Callable[[str, ChunkStream], Awaitable[None]]


class PhraseSession:
    def __init__(self, synth: PhraseSynth) -> None:
        self._synth = synth
        self._stream = ChunkStream()
        self._q: asyncio.Queue[str | None] = asyncio.Queue()
        self._task = asyncio.ensure_future(self._worker())
        self.phrases: list[str] = []

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._stream.__aiter__()

    async def send_text(self, text: str) -> None:
        if text.strip():
            self._q.put_nowait(text.strip())

    async def end_input(self) -> None:
        self._q.put_nowait(None)

    async def cancel(self) -> None:
        self._task.cancel()
        self._stream.end()

    async def _worker(self) -> None:
        try:
            while True:
                phrase = await self._q.get()
                if phrase is None:
                    break
                self.phrases.append(phrase)
                await self._synth(phrase, self._stream)
        except asyncio.CancelledError:
            raise
        except TTSError as exc:
            self._stream.fail(exc)
            return
        except Exception as exc:
            self._stream.fail(TTSError(str(exc)))
            return
        self._stream.end()


__all__ = ["PhraseSession", "PhraseSynth"]

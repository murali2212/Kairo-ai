"""Scripted STT for simulations: reveals words as speech audio arrives."""

from __future__ import annotations

from typing import Any, AsyncIterator, Iterable

from kairo.assistant.contracts import Word
from kairo.voice.audio.frames import AudioFrame
from kairo.voice.clock import Clock
from kairo.voice.stt.base import ResultStream, STTError


class FakeSTT:
    """Each opened session consumes the next scripted utterance.

    A word is revealed per ``ms_per_word`` of *voiced* audio (RMS above
    ``speech_rms``) and emitted as a partial; ``finish`` emits the full text as
    the final after ``final_delay_ms`` (virtual time). ``fail_opens`` makes the
    next N ``open`` calls raise :class:`STTError` (profile fallback tests).
    """

    streaming = True

    def __init__(
        self,
        script: Iterable[str] = (),
        *,
        clock: Clock,
        ms_per_word: float = 200.0,
        final_delay_ms: float = 60.0,
        speech_rms: float = 0.02,
        fail_opens: int = 0,
        name: str = "fake",
    ) -> None:
        self.name = name
        self.script = list(script)
        self._clock = clock
        self.ms_per_word = ms_per_word
        self.final_delay_ms = final_delay_ms
        self.speech_rms = speech_rms
        self.fail_opens = fail_opens
        self.sessions: list[FakeSTTSession] = []

    async def open(self, *, turn_id: str, t0_ms: float) -> FakeSTTSession:
        if self.fail_opens > 0:
            self.fail_opens -= 1
            raise STTError(f"{self.name}: scripted failure")
        text = self.script.pop(0) if self.script else ""
        s = FakeSTTSession(self, text, turn_id)
        self.sessions.append(s)
        return s


class FakeSTTSession:
    def __init__(self, owner: FakeSTT, text: str, turn_id: str) -> None:
        self._o = owner
        self.text = text
        self._words = text.split()
        self._results = ResultStream(turn_id)
        self._voiced_ms = 0.0
        self._revealed = 0
        self._timed: list[Word] = []
        self.fed = 0
        self.finished = False
        self.closed = False

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._results.__aiter__()

    async def feed(self, frame: AudioFrame) -> None:
        if self.finished or self.closed:
            return
        self.fed += 1
        if frame.rms() < self._o.speech_rms:
            return
        self._voiced_ms += frame.duration_ms
        want = min(len(self._words), int(self._voiced_ms // self._o.ms_per_word))
        while self._revealed < want:
            end = frame.t_ms + frame.duration_ms
            self._timed.append(
                Word(self._words[self._revealed], end - self._o.ms_per_word, end)
            )
            self._revealed += 1
            self._results.partial(" ".join(self._words[: self._revealed]), self._timed)

    async def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        await self._o._clock.sleep(self._o.final_delay_ms)
        last = self._timed[-1].end_ms if self._timed else self._o._clock.now_ms()
        words = list(self._timed)
        for w in self._words[self._revealed :]:
            words.append(Word(w, last, last + self._o.ms_per_word))
            last += self._o.ms_per_word
        self._results.final(self.text, words)

    async def close(self) -> None:
        self.closed = True
        self._results.end()


__all__ = ["FakeSTT", "FakeSTTSession"]

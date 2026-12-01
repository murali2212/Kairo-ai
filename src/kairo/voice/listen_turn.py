"""One user turn: STT session, end-of-turn detection and the final transcript."""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

import numpy as np

from kairo.assistant.contracts import Transcript
from kairo.voice.audio.frames import AudioFrame
from kairo.voice.clock import Clock
from kairo.voice.stt.base import STTSession
from kairo.voice.turn import TurnDetector, TurnSignal

logger = logging.getLogger(__name__)

OpenFn = Callable[[str, float], Awaitable[STTSession]]


class ListenTurn:
    """Feeds audio to an STT session and resolves :attr:`final` once.

    ``manual`` turns (hold-to-talk, orb click, dictation) end only through
    :meth:`end`; otherwise the :class:`TurnDetector` ends them.
    """

    def __init__(
        self,
        *,
        turn_id: str,
        trigger: str,
        clock: Clock,
        open_session: OpenFn,
        detector: TurnDetector,
        manual: bool = False,
        detect: bool = True,
        on_partial: Callable[[ListenTurn, Transcript], None] | None = None,
        on_signal: Callable[[ListenTurn, TurnSignal], None] | None = None,
        on_error: Callable[[ListenTurn, BaseException], Awaitable[bool]] | None = None,
        final_timeout_ms: float = 3000.0,
    ) -> None:
        self.turn_id = turn_id
        self.trigger = trigger
        self.manual = manual
        self.detect = detect  # False while a barge-in candidate is undecided
        self._clock = clock
        self._open = open_session
        self.detector = detector
        self._on_partial = on_partial
        self._on_signal = on_signal
        self._on_error = on_error
        self._final_timeout = final_timeout_ms
        self.started_ms = clock.now_ms()
        self.text = ""
        self.speech_ms = 0.0
        self.first_speech_ms: float | None = None
        self.last_speech_end_ms: float | None = None
        self.eos_ms: float | None = None  # when the turn was declared over
        self.finish_called_ms: float | None = None
        self.first_partial_ms: float | None = None
        self._frames: list[AudioFrame] = []
        self._session: STTSession | None = None
        self._backlog_done = False
        self._ending = False
        self._retried = False
        self.final: asyncio.Future[Transcript | None] = (
            asyncio.get_running_loop().create_future()
        )
        self._tasks: list[asyncio.Task[None]] = []

    # ------------------------------------------------------------------
    def start(self, preroll: list[AudioFrame] | None = None) -> None:
        self._frames.extend(preroll or [])
        self._tasks.append(asyncio.ensure_future(self._run()))

    @property
    def done(self) -> bool:
        return self.final.done()

    @property
    def ending(self) -> bool:
        return self._ending

    def audio(self) -> np.ndarray:
        if not self._frames:
            return np.zeros(0, np.float32)
        return np.concatenate([f.as_float() for f in self._frames])

    async def _run(self) -> None:
        while True:
            try:
                self._session = await self._open(
                    self.turn_id,
                    self._frames[0].t_ms if self._frames else self.started_ms,
                )
                self._backlog_done = False
                i = 0
                while i < len(self._frames):  # frames may arrive meanwhile
                    await self._session.feed(self._frames[i])
                    i += 1
                self._backlog_done = True
                if self._ending:
                    self.finish_called_ms = self._clock.now_ms()
                    await self._session.finish()
                async for t in self._session:
                    if t.is_final:
                        self._resolve(t)
                        return
                    self.text = t.text
                    if self.first_partial_ms is None:
                        self.first_partial_ms = self._clock.now_ms()
                    if self._on_partial is not None:
                        self._on_partial(self, t)
                self._resolve(None if not self.text else self._fallback_final())
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("STT failed for %s: %s", self.turn_id, exc)
                await self._close_session()
                retry = (
                    not self._retried
                    and self._on_error is not None
                    and await self._on_error(self, exc)
                )
                if not retry:
                    self._resolve(self._fallback_final() if self.text else None)
                    return
                self._retried = True

    def _fallback_final(self) -> Transcript:
        return Transcript(
            text=self.text, is_final=True, confidence=0.5, turn_id=self.turn_id
        )

    def _resolve(self, t: Transcript | None) -> None:
        if not self.final.done():
            self.final.set_result(t)

    async def feed(self, frame: AudioFrame, is_speech: bool) -> TurnSignal | None:
        if self._ending:
            return None
        self._frames.append(frame)
        if is_speech:
            self.speech_ms += frame.duration_ms
            if self.first_speech_ms is None:
                self.first_speech_ms = frame.t_ms
            self.last_speech_end_ms = frame.t_ms + frame.duration_ms
        if self._session is not None and self._backlog_done:
            try:
                await self._session.feed(frame)
            except Exception as exc:  # surfaced through the session iterator too
                logger.debug("feed failed: %s", exc)
        if self.manual or not self.detect:
            return None
        signal = self.detector.update(
            is_speech, frame.duration_ms, self.text, self.audio
        )
        if signal is not None:
            if self._on_signal is not None:
                self._on_signal(self, signal)
            if signal.kind == "final":
                self.end()
        return signal

    def end(self) -> None:
        """No more audio: ask the STT for its final transcript."""
        if self._ending:
            return
        self._ending = True
        self.eos_ms = self._clock.now_ms()
        if self._session is not None and self._backlog_done:
            self.finish_called_ms = self.eos_ms
            self._tasks.append(asyncio.ensure_future(self._session.finish()))
        self._tasks.append(asyncio.ensure_future(self._deadline()))

    async def _deadline(self) -> None:
        await self._clock.sleep(self._final_timeout)
        if not self.final.done():
            logger.warning("final transcript timed out for %s", self.turn_id)
            self._resolve(self._fallback_final() if self.text else None)
            await self._close_session()

    async def _close_session(self) -> None:
        if self._session is not None:
            s, self._session = self._session, None
            try:
                await s.close()
            except Exception:
                logger.debug("STT close failed", exc_info=True)

    async def cancel(self) -> None:
        self._ending = True
        self._resolve(None)
        for t in self._tasks:
            if not t.done() and t is not asyncio.current_task():
                t.cancel()
        await self._close_session()

    async def wait_final(self) -> Transcript | None:
        try:
            return await self.final
        finally:
            for t in self._tasks:
                if not t.done() and t is not asyncio.current_task():
                    t.cancel()
            await self._close_session()


__all__ = ["ListenTurn", "OpenFn"]

"""Kairo Voice engine: the :class:`~kairo.assistant.interfaces.VoiceEngine`.

Input path (per 20 ms frame): AEC -> level -> VAD -> wake word (idle only) or
the active :class:`ListenTurn` (STT + end of turn) or barge-in tracking while
speaking. Output path: text stream -> phrase chunker -> streaming TTS ->
:class:`PlaybackQueue` -> sink (far-end reference to the AEC).

Events go through the injected ``publish(topic, payload)``:
WAKE, LISTENING, PARTIAL, FINAL, SPEAKING_START/END, BARGE_IN (payload
``{"heard": ...}``) and VOICE_LEVEL (<= 30 Hz).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from collections import deque
from typing import Any, AsyncIterator, Callable

from kairo.assistant.contracts import Topic, Transcript, new_id
from kairo.assistant.interfaces import TranscriptHandler
from kairo.voice import latency as L
from kairo.voice.aec import EchoCanceller, NullEchoCanceller
from kairo.voice.audio.frames import AudioFrame, level_from_rms
from kairo.voice.audio.io import AudioSink, AudioSource
from kairo.voice.barge_in import BargeDecision, BargeInTracker
from kairo.voice.chunker import PhraseChunker
from kairo.voice.clips import ClipCache, is_cacheable
from kairo.voice.clock import Clock
from kairo.voice.config import VoiceConfig
from kairo.voice.dictation import clean_dictation
from kairo.voice.events import VoicePublisher
from kairo.voice.latency import LatencyTracker
from kairo.voice.listen_turn import ListenTurn
from kairo.voice.playback import PlaybackQueue
from kairo.voice.profiles import ProfileManager
from kairo.voice.stt.base import STTSession
from kairo.voice.tts.base import TTSChunk, TTSSession
from kairo.voice.turn import SmartTurnModel, TurnDetector, TurnSignal
from kairo.voice.vad import VAD
from kairo.voice.voice_id import SpeakerVerifier
from kairo.voice.wake import WakeWordDetector

logger = logging.getLogger(__name__)

ENTER_CONVERSATION = re.compile(r"\blet'?s talk\b", re.IGNORECASE)
EXIT_CONVERSATION = re.compile(
    r"\b(that'?s all|that is all|goodbye kairo)\b", re.IGNORECASE
)
SpeculationFn = Callable[[Transcript], Any]


class KairoVoice:
    """Real-time, streaming, interruptible voice engine."""

    def __init__(
        self,
        *,
        config: VoiceConfig,
        source: AudioSource,
        sink: AudioSink,
        profiles: ProfileManager,
        vad: VAD,
        wake: WakeWordDetector | None,
        clock: Clock,
        publisher: VoicePublisher,
        aec: EchoCanceller | None = None,
        turn_model: SmartTurnModel | None = None,
        verifier: SpeakerVerifier | None = None,
        clips: ClipCache | None = None,
        latency: LatencyTracker | None = None,
        on_dictation: Callable[[str], Any] | None = None,
        on_speculative: SpeculationFn | None = None,
        on_speculative_cancel: Callable[[str], Any] | None = None,
    ) -> None:
        self.cfg = config
        self.source = source
        self.sink = sink
        self.profiles = profiles
        self.vad = vad
        self.wake = wake
        self.clock = clock
        self.events = publisher
        self.aec = aec or NullEchoCanceller()
        self.turn_model = turn_model
        self.verifier = verifier
        self.clips = clips
        self.latency = latency or LatencyTracker()
        self.on_dictation = on_dictation
        self.on_speculative = on_speculative
        self.on_speculative_cancel = on_speculative_cancel
        self.mode = config.mode
        self._base_mode = config.mode if config.mode != "conversation" else "wake"
        self._handler: TranscriptHandler | None = None
        self._input_task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._preroll: deque[AudioFrame] = deque(
            maxlen=max(1, int(config.preroll_ms // 20))
        )
        self._turn: ListenTurn | None = None
        self._barge: tuple[BargeInTracker, ListenTurn] | None = None
        self._playback: PlaybackQueue | None = None
        self._speak_lock = asyncio.Lock()
        self._flush_gen = 0
        self._speaking = False
        self._interruptible = True
        self._follow_up_until = float("-inf")
        self._last_eos_ms: float | None = None
        self._dictation_future: asyncio.Future[str] | None = None
        self._speculated: set[str] = set()
        self.heard_text = ""
        self.last_transcript: Transcript | None = None
        self.running = False

    # ------------------------------------------------------------------
    # VoiceEngine protocol
    # ------------------------------------------------------------------
    async def start(self, on_transcript: TranscriptHandler) -> None:
        if self.running:
            return
        self._handler = on_transcript
        self.running = True
        self._input_task = asyncio.ensure_future(self._input_loop())
        prewarm = getattr(self.profiles.stt(), "prewarm", None)
        if callable(prewarm):
            prewarm()
        if self.clips is not None and self.cfg.common_clips:
            self._spawn(self._prewarm_clips())

    async def stop(self) -> None:
        self.running = False
        await self.interrupt()
        for turn in (self._turn, self._barge[1] if self._barge else None):
            if turn is not None:
                await turn.cancel()
        self._turn, self._barge = None, None
        await self.source.close()
        if self._input_task is not None:
            self._input_task.cancel()
            await asyncio.gather(self._input_task, return_exceptions=True)
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.sink.close()

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    async def interrupt(self) -> None:
        """Stop speaking now and drop queued speech (panic / cancel)."""
        self._flush_gen += 1
        if self._playback is not None and not self._playback.stopped:
            self._playback.stop()

    async def speak(
        self, text: AsyncIterator[str] | str, *, interruptible: bool = True
    ) -> None:
        gen = self._flush_gen
        async with self._speak_lock:
            if gen != self._flush_gen:
                await _close_iter(text)
                return
            await self._speak(text, interruptible)

    # ------------------------------------------------------------------
    # Modes
    # ------------------------------------------------------------------
    def set_mode(self, mode: str) -> None:
        if mode not in ("wake", "hold", "conversation"):
            raise ValueError(f"unknown mode {mode!r}")
        self.mode = mode
        if mode != "conversation":
            self._base_mode = mode

    async def listen(self, on: bool) -> None:
        """Orb click / push-to-talk: start a manual turn, or end it now."""
        await (self._begin_manual("click") if on else self._end_manual())

    set_listening = listen

    async def ptt_press(self) -> None:
        await self._begin_manual("ptt")

    async def ptt_release(self) -> None:
        await self._end_manual()

    async def dictation_press(self) -> None:
        self._dictation_future = asyncio.get_running_loop().create_future()
        await self._begin_manual("dictation")

    async def dictation_release(self) -> str:
        fut = self._dictation_future
        await self._end_manual()
        if fut is None:
            return ""
        return await fut

    async def _begin_manual(self, trigger: str) -> None:
        if self._turn is not None and not self._turn.ending:
            return
        if self._speaking:
            await self.interrupt()
        self._start_turn(trigger, manual=True, preroll=False)

    async def _end_manual(self) -> None:
        if self._turn is not None and self._turn.manual:
            self._turn.end()

    def spoken_text(self) -> str:
        """Words of the last utterance that were actually played."""
        return self.heard_text

    # ------------------------------------------------------------------
    # Input path
    # ------------------------------------------------------------------
    async def _input_loop(self) -> None:
        try:
            async for frame in self.source.frames():
                await self._on_frame(frame)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("voice input loop failed")

    async def _on_frame(self, frame: AudioFrame) -> None:
        clean = self.aec.process(frame)
        self._preroll.append(clean)
        self.events.level(level_from_rms(clean.rms()))
        is_speech = self.vad.process(clean) >= self.cfg.vad_threshold
        now = self.clock.now_ms()
        if self._turn is not None:
            await self._turn.feed(clean, is_speech)
            self._check_no_speech(now)
            return
        if self._speaking and self.cfg.barge_in.enabled:
            await self._barge_frame(clean, is_speech, now)
            return
        if self._speaking:
            return
        if self.mode == "conversation" or now < self._follow_up_until:
            if is_speech:
                trigger = "conversation" if self.mode == "conversation" else "follow_up"
                self._start_turn(trigger, preroll=True)
            return
        if self.mode == "wake" and self.wake is not None and self.wake.process(clean):
            self.events.emit(Topic.WAKE, {"phrase": self.cfg.wake_phrase})
            self._start_turn("wake", preroll=False)
            self.latency.record(L.WAKE_TO_LISTENING, self.clock.now_ms() - now)

    def _check_no_speech(self, now: float) -> None:
        turn = self._turn
        if (
            turn is None
            or turn.manual
            or turn.ending
            or turn.first_speech_ms is not None
        ):
            return
        if now - turn.started_ms >= self.cfg.turn.no_speech_timeout_ms:
            self._turn = None
            self._spawn(turn.cancel())  # _finish_turn reports LISTENING off

    def _new_turn(
        self, trigger: str, *, manual: bool, detect: bool = True
    ) -> ListenTurn:
        return ListenTurn(
            turn_id=new_id("turn_"),
            trigger=trigger,
            clock=self.clock,
            open_session=self._open_stt,
            detector=TurnDetector(self.cfg.turn, model=self.turn_model),
            manual=manual,
            detect=detect,
            on_partial=self._on_partial,
            on_signal=self._on_signal,
            on_error=self._on_stt_error,
        )

    def _start_turn(
        self, trigger: str, *, manual: bool = False, preroll: bool
    ) -> ListenTurn:
        turn = self._new_turn(trigger, manual=manual)
        self._turn = turn
        turn.start(list(self._preroll) if preroll else None)
        self.events.emit(
            Topic.LISTENING, {"on": True, "trigger": trigger, "turn_id": turn.turn_id}
        )
        self._spawn(self._finish_turn(turn))
        return turn

    async def _open_stt(self, turn_id: str, t0_ms: float) -> STTSession:
        return await self.profiles.stt().open(turn_id=turn_id, t0_ms=t0_ms)

    async def _on_stt_error(self, turn: ListenTurn, exc: BaseException) -> bool:
        self.profiles.report_error("stt", exc)
        return True  # retry once with the (possibly new) profile's STT

    def _on_partial(self, turn: ListenTurn, t: Transcript) -> None:
        if (
            turn.first_partial_ms is not None
            and turn.first_speech_ms is not None
            and len(t.text.split()) == 1
        ):
            self.latency.record(
                L.STT_FIRST_PARTIAL, turn.first_partial_ms - turn.first_speech_ms
            )
        self.events.emit(Topic.PARTIAL, {"text": t.text, "turn_id": t.turn_id})

    def _on_signal(self, turn: ListenTurn, sig: TurnSignal) -> None:
        if sig.kind == "speculative" and self.on_speculative is not None:
            self._speculated.add(turn.turn_id)
            self._call(
                self.on_speculative, Transcript(turn.text, False, turn_id=turn.turn_id)
            )

    async def _finish_turn(self, turn: ListenTurn) -> None:
        final = await turn.wait_final()
        if self._turn is turn:
            self._turn = None
        if (
            turn.turn_id in self._speculated
            and self.on_speculative_cancel
            and final is None
        ):
            self._call(self.on_speculative_cancel, turn.turn_id)
        self._speculated.discard(turn.turn_id)
        now = self.clock.now_ms()
        if turn.finish_called_ms is not None and final is not None:
            self.profiles.report_latency("stt", now - turn.finish_called_ms)
        if final is None or not final.text.strip():
            self.events.emit(Topic.LISTENING, {"on": False, "turn_id": turn.turn_id})
            self._resolve_dictation("")
            return
        await self._deliver(turn, final, now)

    async def _deliver(self, turn: ListenTurn, final: Transcript, now: float) -> None:
        eos = (
            turn.last_speech_end_ms
            if turn.last_speech_end_ms is not None
            else turn.eos_ms
        )
        self._last_eos_ms = eos
        if eos is not None:
            self.latency.record(L.EOS_TO_FINAL, now - eos)
        if self.verifier is not None and self.verifier.enrolled:
            score, ok = self.verifier.verify(turn.audio())
            final.speaker_score, final.speaker_verified = score, ok
        if not final.started_ms and turn.first_speech_ms is not None:
            final.started_ms = turn.first_speech_ms
        if not final.ended_ms and turn.last_speech_end_ms is not None:
            final.ended_ms = turn.last_speech_end_ms
        final.turn_id = turn.turn_id
        self.last_transcript = final
        self.events.emit(Topic.FINAL, {"text": final.text, "turn_id": final.turn_id})
        self.events.emit(Topic.LISTENING, {"on": False, "turn_id": final.turn_id})
        if turn.trigger == "dictation":
            cleaned = clean_dictation(final.text)
            if self.on_dictation is not None:
                self._call(self.on_dictation, cleaned)
            self._resolve_dictation(cleaned)
            return
        if self.mode == "conversation" and EXIT_CONVERSATION.search(final.text):
            self.mode = self._base_mode
        elif self.mode != "conversation" and ENTER_CONVERSATION.search(final.text):
            self.mode = "conversation"
        if self._base_mode == "wake":
            self._follow_up_until = self.clock.now_ms() + 1000.0 * self.cfg.follow_up_s
        if self._handler is not None:
            self._call(self._handler, final)

    def _resolve_dictation(self, text: str) -> None:
        fut, self._dictation_future = self._dictation_future, None
        if fut is not None and not fut.done():
            fut.set_result(text)

    # ------------------------------------------------------------------
    # Barge-in
    # ------------------------------------------------------------------
    async def _barge_frame(
        self, frame: AudioFrame, is_speech: bool, now: float
    ) -> None:
        if self._barge is None:
            if not is_speech:
                return
            turn = self._new_turn("barge_in", manual=False, detect=False)
            turn.start(list(self._preroll)[-10:-1])
            self._barge = (BargeInTracker(self.cfg.barge_in, now), turn)
        tracker, turn = self._barge
        tracker.on_frame(is_speech, frame.duration_ms, now)
        await turn.feed(frame, is_speech)
        tracker.on_text(turn.text)
        owner_ok: bool | None = None
        needs_owner = (
            self.cfg.barge_in.require_owner
            and self.verifier is not None
            and self.verifier.enrolled
        )
        if needs_owner and tracker.threshold_ms is not None:
            _, owner_ok = self.verifier.verify(turn.audio())  # type: ignore[union-attr]
        decision = tracker.decide(now, owner_ok)
        if decision.action == "interrupt" and (self._interruptible or decision.hard):
            await self._barge_in(decision, tracker, turn)
        elif decision.action == "ignore" or (decision.action == "interrupt"):
            self._barge = None
            self._spawn(turn.cancel())

    async def _barge_in(
        self, d: BargeDecision, tracker: BargeInTracker, turn: ListenTurn
    ) -> None:
        self._barge = None
        heard = ""
        if self._playback is not None:
            self._playback.stop()
            heard = self._playback.spoken_text()
        self._flush_gen += 1
        if tracker.threshold_ms is not None:
            self.latency.record(
                L.BARGE_IN_STOP, self.clock.now_ms() - tracker.threshold_ms
            )
        self.heard_text = heard
        self.events.emit(
            Topic.BARGE_IN,
            {
                "heard": heard,
                "hard": d.hard,
                "reason": d.reason,
                "text": turn.text,
                "turn_id": turn.turn_id,
            },
        )
        turn.detect = True
        self._turn = turn
        self.events.emit(
            Topic.LISTENING,
            {"on": True, "trigger": "barge_in", "turn_id": turn.turn_id},
        )
        self._spawn(self._finish_turn(turn))

    # ------------------------------------------------------------------
    # Output path
    # ------------------------------------------------------------------
    async def _speak(self, text: AsyncIterator[str] | str, interruptible: bool) -> None:
        t_call = self.clock.now_ms()
        eos = self._last_eos_ms
        self._last_eos_ms = None
        pb = PlaybackQueue(
            self.sink, self.clock, aec=self.aec, lead_ms=self.cfg.playback_lead_ms
        )

        def first_audio() -> None:
            now = self.clock.now_ms()
            self.latency.record(L.TTS_FIRST_AUDIO, now - t_call)
            if eos is not None:
                self.latency.record(L.EOS_TO_FIRST_AUDIO, now - eos)
            self.events.emit(Topic.SPEAKING_START, {"turn_id": self._last_turn_id()})

        pb._on_first = first_audio
        self._playback = pb
        self._speaking = True
        self._interruptible = interruptible
        play = asyncio.ensure_future(pb.play())
        feeder = asyncio.ensure_future(self._feed_playback(pb, text))
        try:
            await play
        finally:
            if not play.done() or play.cancelled():  # we were cancelled: silence now
                pb.stop()
                play.cancel()
            feeder.cancel()
            await asyncio.gather(play, feeder, return_exceptions=True)
            self._speaking = False
            self._barge_cleanup()
            self.heard_text = pb.spoken_text()
            if pb.started:
                self.events.emit(
                    Topic.SPEAKING_END,
                    {
                        "interrupted": pb.stopped,
                        "heard": self.heard_text,
                        "turn_id": self._last_turn_id(),
                    },
                )
            if self._base_mode == "wake" and self.last_transcript is not None:
                self._follow_up_until = (
                    self.clock.now_ms() + 1000.0 * self.cfg.follow_up_s
                )
            self._playback = None

    def _barge_cleanup(self) -> None:
        if self._barge is not None:
            _, turn = self._barge
            self._barge = None
            self._spawn(turn.cancel())

    def _last_turn_id(self) -> str:
        return self.last_transcript.turn_id if self.last_transcript else ""

    async def _feed_playback(
        self, pb: PlaybackQueue, text: AsyncIterator[str] | str
    ) -> None:
        try:
            if isinstance(text, str):
                clip = self._clip(text)
                if clip is not None:
                    pb.enqueue(clip)
                    return
            await self._synthesize(pb, text)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("speech synthesis failed")
        finally:
            pb.end_input()

    def _clip(self, text: str) -> TTSChunk | None:
        if self.clips is None or not is_cacheable(text, self.cfg.common_clips):
            return None
        return self.clips.get(self.profiles.tts().voice_key, text)

    async def _synthesize(
        self, pb: PlaybackQueue, text: AsyncIterator[str] | str
    ) -> None:
        """Chunk the text stream into phrases and stream them through TTS.

        If the provider fails before any audio played, the profile manager is
        told and the phrases are replayed once on the (possibly new) provider.
        """
        chunker = PhraseChunker()
        tokens = _tokens(text)
        sent: list[str] = []
        cache = (
            isinstance(text, str)
            and self.clips is not None
            and is_cacheable(text, self.cfg.common_clips)
        )
        collected: list[TTSChunk] = []
        tokens_done = False
        attempt = 0
        while True:
            provider = self.profiles.tts()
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
                self.profiles.report_error("tts", exc)
                if pb.started or attempt >= 1:
                    raise
                attempt += 1
        if cache and collected and not pb.stopped:
            assert self.clips is not None and isinstance(text, str)
            self.clips.put(provider.voice_key, text, _join(collected))

    async def _send_phrase(
        self, session: TTSSession, phrase: str, timing: dict[str, float]
    ) -> None:
        timing.setdefault("first_text", self.clock.now_ms())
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
                timing["first_audio"] = self.clock.now_ms()
                if "first_text" in timing:
                    elapsed = timing["first_audio"] - timing["first_text"]
                    self.profiles.report_latency("tts", elapsed)
            pb.enqueue(chunk)
            if collected is not None:
                collected.append(chunk)

    async def _prewarm_clips(self) -> None:
        try:
            await self.clips.prewarm(self.profiles.tts(), self.cfg.common_clips)  # type: ignore[union-attr]
        except Exception as exc:
            logger.info("clip prewarm skipped: %s", exc)

    # ------------------------------------------------------------------
    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _call(self, fn: Callable[..., Any], *args: Any) -> None:
        try:
            out = fn(*args)
        except Exception:
            logger.exception("voice callback failed")
            return
        if inspect.isawaitable(out):
            self._spawn(_guard(out))


async def _guard(aw: Any) -> None:
    try:
        await aw
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("voice callback failed")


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


async def _close_iter(text: AsyncIterator[str] | str) -> None:
    aclose = getattr(text, "aclose", None)
    if aclose is not None:
        try:
            await aclose()
        except Exception:
            logger.debug("closing text stream failed", exc_info=True)


def _join(chunks: list[TTSChunk]) -> TTSChunk:
    import numpy as np

    rate = chunks[0].sample_rate
    audio = np.concatenate([c.audio for c in chunks])
    words = tuple(w for c in chunks for w in c.words)
    return TTSChunk(audio, rate, words)


__all__ = ["KairoVoice"]

"""``build_voice``: assemble a :class:`KairoVoice` for a profile (or a fake)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np

from kairo.voice.aec import EchoCanceller, NullEchoCanceller, make_echo_canceller
from kairo.voice.audio.io import AudioSink, AudioSource, FakeAudioSink, FakeAudioSource
from kairo.voice.clips import ClipCache
from kairo.voice.clock import Clock, JumpClock, RealClock, VirtualClock
from kairo.voice.config import VoiceConfig
from kairo.voice.engine import KairoVoice
from kairo.voice.events import PROFILE_TOPIC, PublishFn, VoicePublisher
from kairo.voice.latency import LatencyTracker
from kairo.voice.profiles import (
    DEFAULT_PROFILES,
    ProfileManager,
    VoiceProfile,
    apply_overrides,
)
from kairo.voice.providers import ProviderFactory
from kairo.voice.secrets import SecretLookup, default_lookup, mapping_lookup
from kairo.voice.stt.fake import FakeSTT
from kairo.voice.transport import Connector, websockets_connect
from kairo.voice.tts.fake import FakeTTS
from kairo.voice.turn import SmartTurnModel
from kairo.voice.vad import EnergyVAD, make_vad
from kairo.voice.voice_id import (
    EnrollmentStore,
    FakeEmbedder,
    SherpaEcapaEmbedder,
    SpeakerVerifier,
)
from kairo.voice.wake import FakeWakeWord, OpenWakeWordDetector, WakeWordDetector

logger = logging.getLogger(__name__)


def voice_home() -> Path:
    from kairo.core.config import DEFAULT_CONFIG_DIR

    return Path(DEFAULT_CONFIG_DIR) / "voice"


def _config(config: VoiceConfig | Mapping[str, Any] | None) -> VoiceConfig:
    if isinstance(config, VoiceConfig):
        return config
    return VoiceConfig.from_mapping(config)


def build_voice(
    *,
    profile: str = "auto",
    config: VoiceConfig | Mapping[str, Any] | None = None,
    fake: bool = False,
    publish: PublishFn | None = None,
    clock: Clock | None = None,
    source: AudioSource | None = None,
    sink: AudioSink | None = None,
    secrets: SecretLookup | None = None,
    keys: Mapping[str, str] | None = None,
    connect: Connector | None = None,
    http_client: Any = None,
    providers: Mapping[str, Callable[[], Any]] | None = None,
    profiles: Mapping[str, VoiceProfile] | None = None,
    aec: EchoCanceller | None = None,
    wake: WakeWordDetector | None = None,
    verifier: SpeakerVerifier | None = None,
    fake_audio: np.ndarray | Sequence[np.ndarray] | None = None,
    fake_script: Iterable[str] = (),
    wake_at_ms: Iterable[float] = (),
    on_dictation: Callable[[str], Any] | None = None,
    on_speculative: Callable[..., Any] | None = None,
    on_profile_change: Callable[[str, str, str], Any] | None = None,
) -> KairoVoice:
    """Build the voice engine.

    Args:
        profile: ``cloud-fast`` | ``local-gpu`` | ``local-cpu`` | ``hybrid`` |
            ``auto`` (first available in that fallback order). ``config.profile``
            is used when this is ``auto`` and the config names one.
        fake: deterministic engine: fake mic (``fake_audio``, silent by
            default), recording sink, scripted STT (``fake_script``), tone TTS,
            fake wake word firing at ``wake_at_ms``, energy VAD. Uses a
            :class:`VirtualClock` when ``fake_audio`` is given, else a
            :class:`JumpClock` so speech completes instantly.
        publish: bus ``publish(topic, payload)``.
        providers: overrides ``{"stt:<name>": factory, "tts:<name>": factory}``.

    Raises:
        RuntimeError: no profile is usable (missing keys/models); the daemon
            then falls back to text-only voice.
    """
    cfg = _config(config)
    if fake:
        return _build_fake(
            cfg, publish, clock, source, sink, fake_audio, fake_script, wake_at_ms,
            aec, wake, verifier, on_dictation, on_speculative, on_profile_change,
            providers, profiles, profile,
        )  # fmt: skip
    clock = clock or RealClock()
    publisher = VoicePublisher(publish, clock)
    lookup = secrets or (mapping_lookup(keys) if keys else default_lookup)
    factory = ProviderFactory(
        cfg,
        clock=clock,
        secrets=lookup,
        connect=connect or websockets_connect,
        http_client=http_client,
        overrides=providers,
    )
    manager = ProfileManager(
        apply_overrides(profiles or DEFAULT_PROFILES, cfg.profiles),
        factory.stt,
        factory.tts,
        start=profile if profile != "auto" else cfg.profile,
        available=factory.available,
        on_change=_profile_reporter(publisher, on_profile_change),
    )
    if source is None:
        from kairo.voice.audio.devices import SoundDeviceSource

        source = SoundDeviceSource(device=cfg.input_device, clock=clock)
    if sink is None:
        from kairo.voice.audio.devices import SoundDeviceSink

        sink = SoundDeviceSink(
            sample_rate=cfg.output_sample_rate, device=cfg.output_device
        )
    home = voice_home()
    return KairoVoice(
        config=cfg,
        source=source,
        sink=sink,
        profiles=manager,
        vad=make_vad(cfg.vad, silero_model=cfg.silero_model),
        wake=wake or _real_wake(cfg),
        clock=clock,
        publisher=publisher,
        aec=aec or make_echo_canceller(cfg.aec),
        turn_model=SmartTurnModel(cfg.turn.smart_turn_model)
        if cfg.turn.smart_turn_model
        else None,
        verifier=verifier or _real_verifier(cfg, home),
        clips=ClipCache(cfg.clips_dir or home / "clips"),
        latency=LatencyTracker(),
        on_dictation=on_dictation,
        on_speculative=on_speculative,
    )


def _profile_reporter(
    publisher: VoicePublisher, extra: Callable[[str, str, str], Any] | None
) -> Callable[[str, str, str], None]:
    def report(old: str, new: str, reason: str) -> None:
        publisher.emit(PROFILE_TOPIC, {"from": old, "to": new, "reason": reason})
        if extra is not None:
            extra(old, new, reason)

    return report


def _real_wake(cfg: VoiceConfig) -> WakeWordDetector | None:
    if not cfg.wake_model:
        if cfg.mode == "wake":
            logger.warning("no wake word model configured; use the hotkey or orb click")
        return None
    return OpenWakeWordDetector(cfg.wake_model, threshold=cfg.wake_threshold)


def _real_verifier(cfg: VoiceConfig, home: Path) -> SpeakerVerifier | None:
    if not cfg.voice_id_model or not os.path.isfile(cfg.voice_id_model):
        return None
    store = EnrollmentStore(cfg.enrollment_path or home / "owner_voice.json")
    return SpeakerVerifier(
        SherpaEcapaEmbedder(cfg.voice_id_model), store, threshold=cfg.voice_id_threshold
    )


def _build_fake(
    cfg: VoiceConfig,
    publish: PublishFn | None,
    clock: Clock | None,
    source: AudioSource | None,
    sink: AudioSink | None,
    fake_audio: np.ndarray | Sequence[np.ndarray] | None,
    fake_script: Iterable[str],
    wake_at_ms: Iterable[float],
    aec: EchoCanceller | None,
    wake: WakeWordDetector | None,
    verifier: SpeakerVerifier | None,
    on_dictation: Callable[[str], Any] | None,
    on_speculative: Callable[..., Any] | None,
    on_profile_change: Callable[[str, str, str], Any] | None,
    providers: Mapping[str, Callable[[], Any]] | None,
    profiles: Mapping[str, VoiceProfile] | None,
    profile: str,
) -> KairoVoice:
    if clock is None:
        clock = VirtualClock() if fake_audio is not None else JumpClock()
    publisher = VoicePublisher(publish, clock)
    stt = FakeSTT(fake_script, clock=clock)
    tts = FakeTTS(clock=clock, sample_rate=cfg.output_sample_rate)
    builders = {"stt:fake": lambda: stt, "tts:fake": lambda: tts, **(providers or {})}
    table = dict(
        profiles or {"fake": VoiceProfile("fake", "fake", "fake", 1000.0, 1000.0)}
    )
    manager = ProfileManager(
        table,
        lambda n: builders[f"stt:{n}"](),
        lambda n: builders[f"tts:{n}"](),
        start=profile if profile in table else next(iter(table)),
        order=list(table),
        on_change=_profile_reporter(publisher, on_profile_change),
    )
    sink = sink or FakeAudioSink(clock, sample_rate=cfg.output_sample_rate)
    if source is None:
        audio = fake_audio if fake_audio is not None else np.zeros(0, np.int16)
        source = FakeAudioSource(audio, clock)
    return KairoVoice(
        config=cfg,
        source=source,
        sink=sink,
        profiles=manager,
        vad=EnergyVAD(),
        wake=wake or FakeWakeWord(wake_at_ms),
        clock=clock,
        publisher=publisher,
        aec=aec or NullEchoCanceller(),
        verifier=verifier,
        clips=ClipCache(None),
        on_dictation=on_dictation,
        on_speculative=on_speculative,
    )


def fake_verifier(path: str | Path, threshold: float = 0.8) -> SpeakerVerifier:
    """Spectral fake embedder + store at ``path`` (tests and demos)."""
    return SpeakerVerifier(FakeEmbedder(), EnrollmentStore(path), threshold=threshold)


__all__ = ["build_voice", "fake_verifier", "voice_home"]

"""Configuration for Kairo Voice (``[voice]`` in ``kairo.toml``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

MODES = ("wake", "hold", "conversation")


@dataclass(slots=True)
class BargeInConfig:
    enabled: bool = True
    min_speech_ms: float = 250.0  # owner speech needed before we stop talking
    backchannel_max_ms: float = 600.0  # "mm-hmm" longer than this interrupts
    transcript_grace_ms: float = 120.0  # wait this long for words after 250 ms
    require_owner: bool = True  # only when an owner is enrolled


@dataclass(slots=True)
class TurnConfig:
    smart_turn_model: str = ""  # path to smart-turn-v3.x ONNX; "" = heuristic only
    speculative_threshold: float = 0.6
    model_complete_threshold: float = 0.5
    min_silence_ms: float = 200.0
    short_silence_ms: float = 300.0  # transcript ends with . ? !
    medium_silence_ms: float = 700.0
    long_silence_ms: float = 1500.0  # transcript ends with filler/conjunction
    incomplete_timeout_ms: float = 1800.0  # model says "not done" but silence lasts
    no_speech_timeout_ms: float = 6000.0  # after wake, give up if nobody talks
    final_timeout_ms: float = 3000.0  # wait for the transcript; raise for CPU STT


@dataclass(slots=True)
class VoiceConfig:
    """All voice options. Unknown keys from TOML land in ``extra``."""

    profile: str = "auto"  # cloud-fast | local-gpu | local-cpu | hybrid | auto
    mode: str = "wake"  # wake | hold | conversation
    wake_phrase: str = "hey kairo"
    wake_model: str = ""  # openWakeWord ONNX for the custom phrase
    wake_threshold: float = 0.5
    follow_up_s: float = 8.0
    # Without a wake model: transcribe speech locally and act only on what starts
    # with the wake phrase (use a local STT, or every sound goes to the provider).
    require_wake_text: bool = False
    vad: str = "auto"  # silero | energy | auto
    silero_model: str = ""
    vad_threshold: float = 0.5
    aec: str = "auto"  # webrtc | gate | none | auto
    input_device: str | int | None = None
    output_device: str | int | None = None
    output_sample_rate: int = 24000
    playback_lead_ms: float = 40.0
    preroll_ms: float = 400.0
    voice_id_threshold: float = 0.5
    voice_id_model: str = ""  # sherpa-onnx speaker embedding (ECAPA) ONNX
    enrollment_path: str = ""  # "" = <kairo home>/voice/owner_voice.json
    clips_dir: str = ""  # "" = <kairo home>/voice/clips
    common_clips: tuple[str, ...] = (
        "Done.",
        "On it.",
        "Okay.",
        "Sorry, I missed that.",
    )
    wake_replies: tuple[str, ...] = ("Yes?",)  # said after the wake phrase alone
    language: str = "en"
    barge_in: BargeInConfig = field(default_factory=BargeInConfig)
    turn: TurnConfig = field(default_factory=TurnConfig)
    # Per-profile overrides: {"cloud-fast": {"stt": "deepgram", "tts": "cartesia", ...}}
    profiles: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Provider options: {"elevenlabs": {"voice_id": "...", "model_id": "..."}, ...}
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> VoiceConfig:
        """Build from the ``[voice]`` table; nested tables map to sub-configs."""
        cfg = cls()
        if not data:
            return cfg
        names = set(cls.__dataclass_fields__)
        for key, value in data.items():
            k = key.replace("-", "_")
            if k == "barge_in" and isinstance(value, bool):
                cfg.barge_in.enabled = value
            elif k == "barge_in" and isinstance(value, Mapping):
                _apply(cfg.barge_in, value)
            elif k == "turn" and isinstance(value, Mapping):
                _apply(cfg.turn, value)
            elif key in ("cloud-fast", "local-gpu", "local-cpu", "hybrid"):
                cfg.profiles[key] = dict(value)
            elif k in names and k not in ("extra", "profiles", "providers"):
                listed = k in ("common_clips", "wake_replies")
                setattr(cfg, k, tuple(value) if listed else value)
            elif k in ("profiles", "providers") and isinstance(value, Mapping):
                getattr(cfg, k).update({n: dict(v) for n, v in value.items()})
            else:
                cfg.extra[key] = value
        if cfg.mode not in MODES:
            raise ValueError(f"voice.mode must be one of {MODES}, got {cfg.mode!r}")
        return cfg

    def provider_options(self, name: str) -> dict[str, Any]:
        return dict(self.providers.get(name, {}))


def _apply(target: Any, values: Mapping[str, Any]) -> None:
    for key, value in values.items():
        k = key.replace("-", "_")
        if not hasattr(target, k):
            raise ValueError(f"unknown voice option {key!r}")
        setattr(target, k, value)


__all__ = ["MODES", "BargeInConfig", "TurnConfig", "VoiceConfig"]

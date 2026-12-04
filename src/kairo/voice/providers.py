"""Build STT/TTS providers by name from :class:`VoiceConfig`.

STT names: ``deepgram``, ``openai``, ``sherpa-streaming``, ``moonshine``,
``faster-whisper``. TTS names: ``elevenlabs``, ``cartesia``, ``openai``,
``kokoro``, ``piper``, ``pocket``. Provider options come from
``[voice.providers.<name>]`` (e.g. ``model_dir`` for local models).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, Callable, Mapping

from kairo.voice.clock import Clock
from kairo.voice.config import VoiceConfig
from kairo.voice.profiles import VoiceProfile
from kairo.voice.secrets import SecretLookup
from kairo.voice.transport import Connector, websockets_connect

CLOUD = {"deepgram", "elevenlabs", "cartesia", "openai"}
LOCAL_STT = {"sherpa-streaming": "zipformer", "moonshine": "moonshine-v2"}
LOCAL_TTS = {"kokoro", "piper", "pocket"}


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def gpu_available() -> bool:
    if not _has("onnxruntime"):
        return False
    import onnxruntime

    providers = set(onnxruntime.get_available_providers())
    return bool(providers & {"CUDAExecutionProvider", "DmlExecutionProvider"})


class ProviderFactory:
    def __init__(
        self,
        cfg: VoiceConfig,
        *,
        clock: Clock,
        secrets: SecretLookup,
        connect: Connector = websockets_connect,
        http_client: Any = None,
        overrides: Mapping[str, Callable[[], Any]] | None = None,
        gpu: Callable[[], bool] = gpu_available,
    ) -> None:
        self.cfg = cfg
        self._clock = clock
        self._secrets = secrets
        self._connect = connect
        self._http = http_client
        self._overrides = dict(overrides or {})
        self._gpu = gpu

    def _opts(self, name: str) -> dict[str, Any]:
        return self.cfg.provider_options(name)

    def stt(self, name: str) -> Any:
        if f"stt:{name}" in self._overrides:
            return self._overrides[f"stt:{name}"]()
        o = self._opts(name)
        if name == "deepgram":
            from kairo.voice.stt.deepgram import DeepgramSTT

            return DeepgramSTT(
                clock=self._clock, secrets=self._secrets, connect=self._connect, **o
            )
        if name == "openai":
            from kairo.voice.stt.openai import OpenAISTT

            return OpenAISTT(
                clock=self._clock, secrets=self._secrets, client=self._http, **o
            )
        if name in LOCAL_STT:
            from kairo.voice.stt.sherpa import SherpaSTTModel, sherpa_stt

            kind = o.pop("kind", LOCAL_STT[name])
            model = SherpaSTTModel(kind=kind, model_dir=o.pop("model_dir"), **o)
            return sherpa_stt(model, clock=self._clock)
        if name == "faster-whisper":
            from kairo.voice.stt.batch import faster_whisper_stt

            if self.cfg.require_wake_text:  # teach Whisper how the name is spelled
                o.setdefault("initial_prompt", f"{self.cfg.wake_phrase.title()}.")
            return faster_whisper_stt(clock=self._clock, **o)
        raise ValueError(f"unknown STT provider {name!r}")

    def tts(self, name: str) -> Any:
        if f"tts:{name}" in self._overrides:
            return self._overrides[f"tts:{name}"]()
        o = self._opts(name)
        if name == "elevenlabs":
            from kairo.voice.tts.elevenlabs import ElevenLabsTTS

            return ElevenLabsTTS(secrets=self._secrets, connect=self._connect, **o)
        if name == "cartesia":
            from kairo.voice.tts.cartesia import CartesiaTTS

            return CartesiaTTS(secrets=self._secrets, connect=self._connect, **o)
        if name == "openai":
            from kairo.voice.tts.openai import OpenAITTS

            return OpenAITTS(secrets=self._secrets, client=self._http, **o)
        if name in LOCAL_TTS:
            from kairo.voice.tts.sherpa import SherpaTTS, SherpaTTSModel

            return SherpaTTS(
                SherpaTTSModel(kind=name, model_dir=o.pop("model_dir"), **o)
            )
        raise ValueError(f"unknown TTS provider {name!r}")

    # -- availability ------------------------------------------------------
    def provider_ready(self, kind: str, name: str) -> tuple[bool, str]:
        if f"{kind}:{name}" in self._overrides:
            return True, ""
        if name in CLOUD:
            return (True, "") if self._secrets(name) else (False, f"no {name} key")
        if name in LOCAL_STT or name in LOCAL_TTS:
            if not _has("sherpa_onnx"):
                return False, "sherpa-onnx not installed"
            model_dir = self._opts(name).get("model_dir", "")
            if not model_dir or not Path(model_dir).is_dir():
                return False, f"{name} model_dir not set or missing"
            return True, ""
        if name == "faster-whisper":
            return (
                (True, "")
                if _has("faster_whisper")
                else (False, "faster-whisper missing")
            )
        return False, f"unknown provider {name}"

    def available(self, profile: VoiceProfile) -> tuple[bool, str]:
        if profile.needs_gpu and not self._gpu():
            return False, "no CUDA/DirectML GPU"
        for kind, name in (("stt", profile.stt), ("tts", profile.tts)):
            ok, why = self.provider_ready(kind, name)
            if not ok:
                return False, why
        return True, ""


__all__ = ["CLOUD", "LOCAL_STT", "LOCAL_TTS", "ProviderFactory", "gpu_available"]

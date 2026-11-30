"""Tests for speech configuration."""

from kairo.core.config import KairoConfig, SpeechConfig


def test_speech_config_defaults():
    cfg = SpeechConfig()
    assert cfg.backend == "auto"
    assert cfg.model == "base"
    assert cfg.language == ""
    assert cfg.device == "auto"
    assert cfg.compute_type == "float16"


def test_kairo_config_has_speech():
    cfg = KairoConfig()
    assert hasattr(cfg, "speech")
    assert isinstance(cfg.speech, SpeechConfig)
    assert cfg.speech.backend == "auto"


def test_kairo_system_has_speech_backend():
    """KairoSystem has a speech_backend attribute."""
    from kairo.system import KairoSystem

    assert "speech_backend" in KairoSystem.__dataclass_fields__

"""Daemon assembly: optional subsystem loading, config, lifecycle, health."""

from __future__ import annotations

import asyncio
import sys
import types

import pytest

import kairo.assistant as assistant_pkg
from kairo.assistant import daemon
from kairo.assistant.contracts import ActionResult, ReflexResult
from kairo.assistant.daemon import AssistantConfig, KeyStoreUnavailable, build_kairo
from kairo.assistant.fallbacks import (
    ConservativeGuardian,
    EchoModelHub,
    NullModelHub,
    TextVoice,
)
from kairo.assistant.interfaces import ToolCallRequest
from kairo.assistant.prompt import SkillMatcher, _skill_text, tool_result_message

from ._fakes import FakeProvider, FakeReflex, FakeVoice


@pytest.fixture
def fake_packages(monkeypatch):  # type: ignore[no-untyped-def]
    """Install fake ``kairo.reflex``/``hands``/``eyes``/``skillpack`` modules."""
    seen: dict[str, dict] = {}

    reflex_mod = types.ModuleType("kairo.reflex")

    def build_reflex(*, fake: bool = False, app_index=None):  # type: ignore[no-untyped-def]
        seen["reflex"] = {"fake": fake, "app_index": app_index}
        return FakeReflex({"hi": ReflexResult(handled=True, reply="Hello!")})

    reflex_mod.build_reflex = build_reflex  # type: ignore[attr-defined]

    hands_mod = types.ModuleType("kairo.hands")
    hands_mod.build_providers = lambda **kw: [FakeProvider(["apps.open"])]  # type: ignore[attr-defined]
    hands_mod.build_app_index = lambda *, fake=False: "APP_INDEX"  # type: ignore[attr-defined]

    eyes_mod = types.ModuleType("kairo.eyes")

    def eyes_providers(*, fake: bool = False, publish=None):  # type: ignore[no-untyped-def]
        seen["eyes"] = {"publish": publish}
        return [FakeProvider(["overlay.draw"])]

    eyes_mod.build_providers = eyes_providers  # type: ignore[attr-defined]

    router_mod = types.ModuleType("kairo.router")

    def build_router(*, fake: bool = False):  # type: ignore[no-untyped-def]
        raise RuntimeError("router model missing")

    router_mod.build_router = build_router  # type: ignore[attr-defined]

    skill_mod = types.ModuleType("kairo.skillpack")
    skill_mod.match_skills = lambda q, k: [  # type: ignore[attr-defined]
        ("obj", 0.9)
    ]

    for name, mod in {
        "kairo.reflex": reflex_mod,
        "kairo.hands": hands_mod,
        "kairo.eyes": eyes_mod,
        "kairo.router": router_mod,
        "kairo.skillpack": skill_mod,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    # Hide the real subsystems this fixture does not fake, so the fallback paths
    # stay under test as real packages get merged in (None makes import fail).
    for name in ("kairo.guardian", "kairo.models", "kairo.voice", "kairo.extend"):
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setattr(daemon, "_logged_missing", set())
    return seen


def test_build_with_optional_subsystems(fake_packages) -> None:  # type: ignore[no-untyped-def]
    k = build_kairo(fake=True, config={"ipc": False})
    st = {name: s.status for name, s in k.status.items()}
    assert st["reflex"] == "real" and st["router"] == "fallback"
    assert st["guardian"] == "fallback" and st["tools"] == "real"
    assert k.status["tools"].detail == "hands,eyes"
    assert fake_packages["reflex"] == {"fake": True, "app_index": "APP_INDEX"}
    assert fake_packages["eyes"]["publish"] == k.bus.publish
    assert isinstance(k.guardian, ConservativeGuardian)
    assert isinstance(k.hub, EchoModelHub)
    assert {"apps.open", "overlay.draw"} <= set(k.registry.available())


def test_build_uses_real_guardian_when_installed() -> None:
    from kairo.guardian import Guardian

    k = build_kairo(fake=True, config={"ipc": False})
    assert k.status["guardian"].status == "real"
    assert isinstance(k.guardian, Guardian)


def test_build_real_mode_without_models_uses_null_hub(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KAIRO_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        "[ui]\nport = 40001\n[assistant]\nconfirm_timeout_s = 5\nbogus = 1\n"
    )
    monkeypatch.setattr(
        "kairo.core.paths.get_config_path", lambda: tmp_path / "config.toml"
    )
    k = build_kairo(load_subsystems=False)
    assert isinstance(k.hub, NullModelHub)
    assert k.config.port == 40001 and k.config.confirm_timeout_s == 5
    cfg = AssistantConfig.from_mapping({"config_dir": "~/x"})
    assert cfg.config_dir is not None and "~" not in str(cfg.config_dir)
    assert AssistantConfig(config_dir=tmp_path).resolved_config_dir() == tmp_path


def test_config_load_survives_bad_file(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    bad = tmp_path / "bad.toml"
    bad.write_text("not = [valid")
    monkeypatch.setattr("kairo.core.paths.get_config_path", lambda: bad)
    assert AssistantConfig.load().port == 47821


@pytest.mark.asyncio
async def test_lifecycle_health_and_skills(fake_packages, tmp_path) -> None:  # type: ignore[no-untyped-def]
    voice = FakeVoice()
    k = build_kairo(
        fake=True,
        config={"port": 0, "config_dir": str(tmp_path)},
        voice=voice,
    )
    assert assistant_pkg.health() == {"ok": False, "running": False}
    await k.start()
    await k.start()  # idempotent
    assert voice.on_transcript is not None
    h = assistant_pkg.health()
    assert h["running"] and h["ok"] and "router" in h["degraded"]
    assert h["ipc_port"] == k.ipc.port and h["tools"] >= 5
    out = await k.ask("hi")
    assert out.reply == "Hello!"
    # skills from the fake skillpack come back through the tolerant adapter
    assert k.loop.skills.snippet("anything") == ""  # tuple of a plain str: no text
    await k.stop()
    await k.stop()
    assert daemon.current() is None and not k.health()["running"]


@pytest.mark.asyncio
async def test_voice_start_failure_falls_back_to_text(tmp_path) -> None:  # type: ignore[no-untyped-def]
    class BrokenVoice(FakeVoice):
        async def start(self, on_transcript) -> None:  # type: ignore[no-untyped-def]
            raise OSError("no microphone")

    k = build_kairo(
        fake=True, config={"ipc": False}, voice=BrokenVoice(), load_subsystems=False
    )
    await k.start()
    assert isinstance(k.voice, TextVoice) and k.speaker.voice is k.voice
    assert k.status["voice"].status == "fallback"
    await k.stop()


@pytest.mark.asyncio
async def test_run_forever_stops_on_request(tmp_path) -> None:  # type: ignore[no-untyped-def]
    k = build_kairo(fake=True, config={"ipc": False}, load_subsystems=False)
    runner = asyncio.create_task(k.run_forever())
    for _ in range(100):
        if k.running:
            break
        await asyncio.sleep(0.005)
    k.request_stop()
    await asyncio.wait_for(runner, 2)
    assert not k.running


@pytest.mark.asyncio
async def test_listen_set_key_and_misc_backend(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[bool] = []

    class ListeningVoice(FakeVoice):
        async def listen(self, on: bool) -> None:
            calls.append(on)

    k = build_kairo(
        fake=True,
        config={"ipc": False},
        voice=ListeningVoice(),
        load_subsystems=False,
    )
    await k.start()
    await k.listen(True)
    assert calls == [True] and k.orb.listening
    monkeypatch.setitem(sys.modules, "kairo.models", types.ModuleType("kairo.models"))
    with pytest.raises(KeyStoreUnavailable):
        await k.set_key("openai", "sk-x")
    stored: dict[str, str] = {}
    mod = types.ModuleType("kairo.models")
    mod.set_key = lambda p, key: stored.__setitem__(p, key)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "kairo.models", mod)
    await k.set_key("groq", "gsk_x")
    assert stored == {"groq": "gsk_x"}

    def broken() -> dict:
        raise RuntimeError

    k.hub.current = broken  # type: ignore[method-assign]
    assert k.ui_state()["models"] == {}
    k.overlay_event("overlay.done", {"id": "x"})
    assert k.send_text("hello").startswith("turn_")
    await k.cancel()
    await k.stop()


def test_lazy_build_alias() -> None:
    k = assistant_pkg.build_kairo(
        fake=True, config={"ipc": False}, load_subsystems=False
    )
    assert k.status["guardian"].status == "fallback"


def test_skill_text_variants_and_tool_result_truncation() -> None:
    class Obj:
        name = "video"
        summary = "Cut on beats."

    assert _skill_text(Obj()) == ("video", "Cut on beats.")
    assert _skill_text(({"name": "a", "description": "d" * 700}, 0.5))[1].endswith("…")
    assert _skill_text({"instructions": ""}) == ("skill", "")
    m = SkillMatcher(lambda q, k: [{"name": "x", "summary": "y"}] * 5, top_k=2)
    assert m.snippet("q").count("- x: y") == 2
    assert m.snippet("  ") == ""

    def boom(q, k):  # type: ignore[no-untyped-def]
        raise RuntimeError

    assert SkillMatcher(boom).snippet("q") == ""
    msg = tool_result_message(
        ToolCallRequest("c", "files.search", {}),
        ActionResult(ok=True, output={"rows": ["x" * 100] * 100, "o": object()}),
    )
    assert msg.content.endswith("…(truncated)") and msg.role == "tool"

"""Integration: the assistant core wired to the REAL Reflex, Router and Guardian."""

from __future__ import annotations

import pytest

from kairo.assistant.contracts import Action, ActionResult, Origin, RiskLevel
from kairo.assistant.daemon import build_kairo
from kairo.guardian import Guardian
from kairo.reflex.engine import Reflex
from kairo.router import Router

from ._fakes import FakeProvider

TOOLS = ["apps.open", "apps.close", "system.volume", "files.delete", "windows.layout"]

pytestmark = pytest.mark.asyncio


def _kairo(provider: FakeProvider, **config):  # type: ignore[no-untyped-def]
    return build_kairo(fake=True, providers=[provider], config={"ipc": False, **config})


async def test_real_subsystems_are_wired() -> None:
    k = _kairo(FakeProvider(TOOLS))
    assert isinstance(k.reflex, Reflex)
    assert isinstance(k.router, Router)
    assert isinstance(k.guardian, Guardian)
    assert {"answer.math", "answer.convert"} <= set(k.registry.available())
    st = {n: s.status for n, s in k.status.items()}
    assert st["reflex"] == st["router"] == st["guardian"] == "real"


async def test_instant_command_runs_through_guardian_and_provider() -> None:
    p = FakeProvider(TOOLS)
    k = _kairo(p)
    out = await k.turns.handle("hey kairo open spotify", origin=Origin.VOICE)
    assert out.route == "instant"
    assert [(a.tool, a.args) for a in p.calls] == [("apps.open", {"name": "Spotify"})]
    assert "Spotify" in out.reply


async def test_math_answer_needs_no_provider_or_model() -> None:
    p = FakeProvider(TOOLS)
    k = _kairo(p)
    out = await k.turns.handle("what's 15 percent of 2400", origin=Origin.VOICE)
    assert out.route == "instant" and "360" in out.reply
    assert p.calls == []


async def test_taught_shortcut_replays_with_replay_origin() -> None:
    p = FakeProvider(TOOLS)
    k = _kairo(p)
    taught = await k.turns.handle(
        "when I say focus mode, close notepad and open calculator", origin=Origin.VOICE
    )
    assert taught.route == "instant"
    p.calls.clear()
    out = await k.turns.handle("focus mode", origin=Origin.VOICE)
    assert out.route == "instant"
    assert [a.tool for a in p.calls] == ["apps.close", "apps.open"]
    assert all(a.origin == Origin.REPLAY for a in p.calls)


async def test_failed_verification_invalidates_learned_replay() -> None:
    def volume(action: Action) -> ActionResult:
        # The replayed action can no longer be verified on this machine.
        return ActionResult(ok=True, message="Volume set.", verified=False)

    p = FakeProvider(TOOLS, behaviour={"system.volume": volume})
    k = _kairo(p)
    phrase = "make the room cozy"
    assert not k.reflex.handle(phrase).handled
    learned = k.reflex.learn(
        phrase,
        [Action("system.volume", {"level": 10})],
        [ActionResult(ok=True, message="Volume 10.", verified=True)],
    )
    assert learned and k.reflex.handle(phrase).handled
    out = await k.turns.handle(phrase, origin=Origin.VOICE)
    assert out.route == "instant"
    assert not k.reflex.handle(phrase).handled  # dropped; the AI will relearn it


async def test_user_taught_shortcut_survives_a_failed_replay() -> None:
    p = FakeProvider(
        TOOLS,
        behaviour={"apps.close": lambda a: ActionResult(ok=False, message="No.")},
    )
    k = _kairo(p)
    await k.turns.handle("when I say quiet time, close notepad", origin=Origin.VOICE)
    await k.turns.handle("quiet time", origin=Origin.VOICE)
    assert k.reflex.handle("quiet time").handled  # kept: the owner named it


async def test_guardian_blocks_system_file_delete_end_to_end() -> None:
    p = FakeProvider(TOOLS)
    k = _kairo(p)
    res = await k.executor.execute(
        Action(
            "files.delete",
            {"paths": [r"C:\Windows\System32\drivers\etc\hosts"]},
            origin=Origin.AGENT,
        )
    )
    assert not res.ok
    assert p.calls == []
    assert (
        k.guardian.authorize(
            Action("files.delete", {"paths": [r"C:\Windows\System32"]})
        ).level
        == RiskLevel.L3
    )


async def test_learned_state_persists_across_restarts(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KAIRO_GUARDIAN_DIR", str(tmp_path / "guardian"))
    cfg = {"ipc": False, "voice": False, "config_dir": str(tmp_path)}
    p = FakeProvider(TOOLS)
    k1 = build_kairo(providers=[p], config=cfg)
    await k1.turns.handle("when I say movie time, volume 80", origin=Origin.VOICE)
    assert (tmp_path / "reflex.json").exists()
    k2 = build_kairo(providers=[FakeProvider(TOOLS)], config=cfg)
    res = k2.reflex.handle("movie time")
    assert res.handled and res.actions[0].tool == "system.volume"

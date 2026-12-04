"""Panic: three ways to stop everything, none of which can be swallowed or overridden.

A voice phrase, /orb/panic (the Ctrl+Alt+End hotkey), and the chat box button.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from kairo.assistant.contracts import Origin
from kairo.assistant.daemon import build_kairo

from ._fakes import FakeProvider

TOOLS = ["apps.open", "apps.close", "system.volume"]


@pytest_asyncio.fixture
async def core(tmp_path):  # type: ignore[no-untyped-def]
    k = build_kairo(
        fake=True,
        providers=[FakeProvider(TOOLS)],
        config={"port": 0, "config_dir": str(tmp_path), "voice": False, "orb": False},
    )
    await k.start()
    yield k
    await k.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "phrase",
    [
        "panic",
        "Panic!",
        "emergency stop",
        "stop everything",
        "kairo, stop all",
        "freeze",
    ],
)
async def test_panic_phrases_halt_everything_and_resume_restores(core, phrase) -> None:  # type: ignore[no-untyped-def]
    out = await core.turns.handle(phrase, origin=Origin.VOICE)
    assert out.handled_by == "control" and "resume" in out.reply.lower()
    assert core.guardian.is_halted
    blocked = await core.turns.handle("open spotify", origin=Origin.VOICE)
    assert "stopped" in blocked.reply.lower()
    assert core.registry.provider_for("apps.open").calls == []  # nothing ran
    back = await core.turns.handle("resume", origin=Origin.VOICE)
    assert not core.guardian.is_halted and "back" in back.reply.lower()


@pytest.mark.asyncio
async def test_a_taught_shortcut_cannot_override_panic(core) -> None:  # type: ignore[no-untyped-def]
    await core.turns.handle("when I say panic, open calculator", origin=Origin.VOICE)
    await core.turns.handle("panic", origin=Origin.VOICE)
    assert core.guardian.is_halted
    assert core.registry.provider_for("apps.open").calls == []


@pytest.mark.asyncio
async def test_panic_works_while_a_confirmation_is_pending(core) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    from kairo.assistant.contracts import Action

    provider = FakeProvider(["files.delete"])
    core.registry.register(provider)
    task = asyncio.create_task(
        core.executor.execute(
            Action(
                "files.delete", {"paths": ["~/Downloads/a.zip"]}, origin=Origin.VOICE
            )
        )
    )
    for _ in range(200):  # wait until the Yes/No card is up
        if core.broker.pending is not None:
            break
        await asyncio.sleep(0.01)
    assert core.broker.pending is not None
    out = await core.turns.handle("panic", origin=Origin.VOICE)
    assert out.handled_by == "control" and core.guardian.is_halted
    result = await asyncio.wait_for(task, 5)
    assert not result.ok  # the waiting delete was refused, never run
    assert provider.calls == []


@pytest.mark.asyncio
async def test_orb_panic_route_needs_the_token_and_halts(core) -> None:  # type: ignore[no-untyped-def]
    url = f"http://127.0.0.1:{core.ipc.port}/orb/panic"
    async with httpx.AsyncClient(timeout=10) as c:
        assert (await c.get(url)).status_code == 401
        assert (await c.get(url, headers={"X-Kairo-Token": "wrong"})).status_code == 401
        assert not core.guardian.is_halted
        ok = await c.get(url, headers={"X-Kairo-Token": core.ipc.token})
        bad_host = await c.get(
            url, headers={"X-Kairo-Token": core.ipc.token, "Host": "evil.example:80"}
        )
    assert ok.status_code == 200 and "resume" in ok.text.lower()
    assert core.guardian.is_halted
    assert bad_host.status_code == 403


def test_chat_box_has_stop_and_resume_buttons() -> None:
    html = (
        Path(__file__).resolve().parents[2] / "src/kairo/assistant/static/chat.html"
    ).read_text(encoding="utf-8")
    assert 'id="panic"' in html and 'id="resume"' in html
    assert '"assistant.panic"' in html and '"assistant.resume"' in html


def test_orb_has_the_panic_hotkey_wired_to_kairo() -> None:
    src = (Path(__file__).resolve().parents[2] / "desktop/orb/OrbPopup.cs").read_text(
        encoding="utf-8"
    )
    assert "Keys.End" in src and "PanicRequested" in src
    assert '"/orb/panic"' in src and "SpeakAsyncCancelAll" in src

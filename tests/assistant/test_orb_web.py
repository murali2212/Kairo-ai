"""The desktop orb's HTTP route, the dashboard page, and the orb launcher."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from kairo.assistant.daemon import build_kairo
from kairo.assistant.orb_launcher import OrbLauncher, find_orb_exe

from ._fakes import FakeProvider

TOOLS = ["apps.open", "apps.close", "system.volume"]


@pytest_asyncio.fixture
async def core(tmp_path):  # type: ignore[no-untyped-def]
    provider = FakeProvider(TOOLS)
    k = build_kairo(
        fake=True,
        providers=[provider],
        config={"port": 0, "config_dir": str(tmp_path), "voice": False, "orb": False},
    )
    await k.start()
    k.test_provider = provider  # type: ignore[attr-defined]
    yield k
    await k.stop()


def _url(k, path: str) -> str:  # type: ignore[no-untyped-def]
    return f"http://127.0.0.1:{k.ipc.port}{path}"


async def _get(k, path: str, **kw):  # type: ignore[no-untyped-def]
    async with httpx.AsyncClient(timeout=10) as c:
        return await c.get(_url(k, path), **kw)


@pytest.mark.asyncio
async def test_orb_ask_runs_a_turn_and_returns_the_reply(core) -> None:  # type: ignore[no-untyped-def]
    seen: list[tuple[str, dict]] = []
    core.bus.subscribe("voice.final", lambda t, p: seen.append((t, dict(p))))
    r = await _get(
        core,
        "/orb/ask",
        params={"text": "open spotify"},
        headers={"X-Kairo-Token": core.ipc.token},
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "Spotify" in r.text
    assert [(a.tool, a.args) for a in core.test_provider.calls] == [
        ("apps.open", {"name": "Spotify"})
    ]
    await core.bus.drain()
    assert seen and seen[0][1]["text"] == "open spotify"


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, "", "wrong-token"])
async def test_orb_ask_requires_the_token(core, token) -> None:  # type: ignore[no-untyped-def]
    headers = {} if token is None else {"X-Kairo-Token": token}
    r = await _get(core, "/orb/ask", params={"text": "open spotify"}, headers=headers)
    assert r.status_code == 401
    assert core.test_provider.calls == []


@pytest.mark.asyncio
async def test_rejects_foreign_host_and_origin(core) -> None:  # type: ignore[no-untyped-def]
    good = {"X-Kairo-Token": core.ipc.token}
    r = await _get(
        core,
        "/orb/ask",
        params={"text": "open spotify"},
        headers={**good, "Host": "evil.example:80"},
    )
    assert r.status_code == 403  # DNS-rebinding defence
    r = await _get(
        core,
        "/orb/ask",
        params={"text": "open spotify"},
        headers={**good, "Origin": "https://evil.example"},
    )
    assert r.status_code == 403
    assert core.test_provider.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["", "   ", "x" * 2001])
async def test_orb_ask_validates_text(core, text) -> None:  # type: ignore[no-untyped-def]
    r = await _get(
        core,
        "/orb/ask",
        params={"text": text},
        headers={"X-Kairo-Token": core.ipc.token},
    )
    assert r.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/chat", "/dashboard"])
async def test_chat_page_is_served_without_secrets(core, path) -> None:  # type: ignore[no-untyped-def]
    r = await _get(core, path)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and "connect-src ws://127.0.0.1:*" in csp
    assert r.headers["cache-control"] == "no-store"
    assert core.ipc.token not in r.text
    assert 'id="model"' in r.text and "models.switch" in r.text
    assert (await _get(core, "/orb/health")).text == "ok\n"
    assert (await _get(core, "/nope")).status_code == 404


@pytest.mark.asyncio
async def test_model_picker_methods_go_through_the_real_model_tools(core) -> None:  # type: ignore[no-untyped-def]
    from kairo.assistant.ipc_client import IPCClient

    async with IPCClient(
        port=core.ipc.port, config_dir=core.config.config_dir, client="dashboard"
    ) as c:
        listed = await c.call("models.list")
        assert "smart" in listed["roles"] and listed["message"]
        out = await c.call("models.switch", {"target": "claude", "role": "all"})
        assert out["ok"], out
        now = await c.call("models.list")
        assert all(
            chain[0].startswith("anthropic:")
            for role, chain in now["roles"].items()
            if role in {"fast", "smart", "code"}
        )
        back = await c.call("models.switch", {"target": "auto"})
        assert back["ok"], back
        assert (await c.call("models.list"))["roles"]["smart"] == listed["roles"][
            "smart"
        ]


# ---------------------------------------------------------------- launcher


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, args, **kw):  # type: ignore[no-untyped-def]
        self.calls.append((list(args), kw))
        return self

    def wait(self, timeout=None):  # type: ignore[no-untyped-def]
        return 0


def _exe(tmp_path: Path) -> Path:
    exe = tmp_path / "OrbPopup.exe"
    exe.write_bytes(b"MZ")
    return exe


def test_launcher_restarts_orb_hidden_with_kairo_address(tmp_path) -> None:  # type: ignore[no-untyped-def]
    run = Recorder()
    exe = _exe(tmp_path)
    launcher = OrbLauncher(
        exe, url="http://127.0.0.1:47821", token="tok", runner=run, platform="win32"
    )
    assert launcher.start()
    (first, _), (second, kw) = run.calls
    assert first == [str(exe), "--exit"]  # close any older copy first
    assert second == [str(exe), "--background"]
    assert kw["env"]["KAIRO_URL"] == "http://127.0.0.1:47821"
    assert kw["env"]["KAIRO_UI_TOKEN"] == "tok"
    assert kw["cwd"] == str(tmp_path)
    launcher.stop()
    assert run.calls[-1][0] == [str(exe), "--exit"]


def test_launcher_show_is_throttled(tmp_path) -> None:  # type: ignore[no-untyped-def]
    now = [100.0]
    run = Recorder()
    launcher = OrbLauncher(
        _exe(tmp_path),
        url="u",
        token="t",
        runner=run,
        platform="win32",
        clock=lambda: now[0],
    )
    launcher.start()
    launcher.show()
    launcher.show()
    now[0] += 3.5
    launcher.show()
    shows = [c for c, _ in run.calls if c[-1] == "--show"]
    assert len(shows) == 2


def test_launcher_is_a_no_op_off_windows_or_without_exe(tmp_path) -> None:  # type: ignore[no-untyped-def]
    run = Recorder()
    assert not OrbLauncher(
        _exe(tmp_path), url="u", token="t", runner=run, platform="linux"
    ).start()
    assert not OrbLauncher(
        None, url="u", token="t", runner=run, platform="win32"
    ).start()
    assert run.calls == []


def test_find_orb_exe_prefers_env_then_config_dir(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    cfg = tmp_path / "cfg"
    (cfg / "orb").mkdir(parents=True)
    in_cfg = _exe(cfg / "orb")
    monkeypatch.delenv("KAIRO_ORB_EXE", raising=False)
    assert find_orb_exe(cfg) == in_cfg
    env_exe = _exe(tmp_path)
    monkeypatch.setenv("KAIRO_ORB_EXE", str(env_exe))
    assert find_orb_exe(cfg) == env_exe


@pytest.mark.asyncio
async def test_daemon_starts_orb_only_on_windows_with_exe(
    tmp_path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    import sys

    monkeypatch.delenv("KAIRO_ORB_EXE", raising=False)
    k = build_kairo(
        fake=True,
        config={"port": 0, "config_dir": str(tmp_path), "voice": False, "orb": True},
    )
    await k.start()
    try:
        if sys.platform == "win32" and find_orb_exe(tmp_path) is not None:
            assert k.orb_launcher is not None and k.orb_launcher.started
        else:
            assert k.orb_launcher is None  # nothing to launch here
    finally:
        await k.stop()
    assert k.orb_launcher is None or not k.orb_launcher.started


@pytest.mark.asyncio
async def test_fake_builds_never_start_the_orb_by_default(tmp_path) -> None:  # type: ignore[no-untyped-def]
    k = build_kairo(fake=True, config={"port": 0, "config_dir": str(tmp_path)})
    assert k.config.orb is False


def test_overlay_launcher_starts_with_no_args_and_exits_with_exit(
    tmp_path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    from kairo.assistant.orb_launcher import OVERLAY_EXE_NAME, find_overlay_exe

    monkeypatch.delenv("KAIRO_OVERLAY_EXE", raising=False)
    (tmp_path / "overlay").mkdir()
    exe = tmp_path / "overlay" / OVERLAY_EXE_NAME
    exe.write_bytes(b"MZ")
    assert find_overlay_exe(tmp_path) == exe  # found in <config dir>/overlay
    run = Recorder()
    launcher = OrbLauncher(
        exe,
        url="http://127.0.0.1:1",
        token="t",
        runner=run,
        platform="win32",
        start_args=(),
        label="screen overlay",
    )
    assert launcher.start()
    assert [c for c, _ in run.calls] == [[str(exe), "--exit"], [str(exe)]]
    launcher.stop()
    assert run.calls[-1][0] == [str(exe), "--exit"]

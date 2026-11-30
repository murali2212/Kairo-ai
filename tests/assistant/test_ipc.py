"""UI protocol tests with a real websockets client against the real server."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import sys

import pytest
import pytest_asyncio
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from kairo.assistant.contracts import Action, ReflexResult
from kairo.assistant.daemon import AssistantConfig, build_kairo
from kairo.assistant.ipc import jsonable, origin_allowed, read_token
from kairo.assistant.ipc_client import IPCClient, IPCClientError

from ._fakes import FakeGuardian, FakeProvider, FakeReflex, FakeVoice, ScriptedHub

pytestmark = pytest.mark.asyncio

SECRET = "sk-test-SUPERSECRETKEYVALUE1234567890"


class VaultHub(ScriptedHub):
    def __init__(self) -> None:
        super().__init__([])
        self.keys: dict[str, str] = {}

    async def set_key(self, provider: str, key: str) -> None:
        self.keys[provider] = key


@pytest_asyncio.fixture
async def core(tmp_path):  # type: ignore[no-untyped-def]
    reflex = FakeReflex(
        {
            "open spotify": ReflexResult(
                handled=True,
                actions=[Action("apps.open", {"name": "Spotify"})],
                reply="Opening Spotify.",
            ),
            "delete it": ReflexResult(
                handled=True, actions=[Action("files.delete", {"paths": ["a"]})]
            ),
        }
    )
    k = build_kairo(
        fake=True,
        config=AssistantConfig(port=0, config_dir=tmp_path),
        reflex=reflex,
        hub=VaultHub(),
        guardian=FakeGuardian(),
        voice=FakeVoice(),
        providers=[FakeProvider(["apps.open", "files.delete"])],
        load_subsystems=False,
    )
    await k.start()
    yield k
    await k.stop()


def url(k) -> str:  # type: ignore[no-untyped-def]
    return f"ws://127.0.0.1:{k.ipc.port}/ws"


async def hello(ws, token: str, client: str = "dashboard") -> dict:  # type: ignore[no-untyped-def]
    await ws.send(
        json.dumps({"type": "hello", "token": token, "client": client, "version": 1})
    )
    return json.loads(await ws.recv())


async def test_token_file_and_welcome_state(core) -> None:  # type: ignore[no-untyped-def]
    path = core.ipc.token_path
    assert path.name == "ui_token" and read_token(path.parent) == core.ipc.token
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    async with connect(url(core)) as ws:
        welcome = await hello(ws, core.ipc.token)
    assert welcome["type"] == "welcome"
    state = welcome["state"]
    assert set(state) == {"orb", "speaking", "listening", "tasks", "models"}
    assert state["orb"] == "idle" and state["models"]["fast"] == ["fake:fast"]


@pytest.mark.parametrize(
    "first",
    [
        {"type": "hello", "token": "wrong"},
        {"type": "call", "id": 1, "method": "state.get"},
        "not json",
        {"type": "hello"},
    ],
)
async def test_auth_failure_closes_4401(core, first) -> None:  # type: ignore[no-untyped-def]
    async with connect(url(core)) as ws:
        await ws.send(first if isinstance(first, str) else json.dumps(first))
        with pytest.raises(ConnectionClosed) as exc:
            await ws.recv()
    assert exc.value.rcvd.code == 4401


async def test_hello_timeout_closes(core) -> None:  # type: ignore[no-untyped-def]
    core.ipc.hello_timeout_s = 0.05
    async with connect(url(core)) as ws:
        with pytest.raises(ConnectionClosed) as exc:
            await ws.recv()
    assert exc.value.rcvd.code == 4401


@pytest.mark.parametrize(
    "origin",
    ["https://evil.example", "http://localhost.evil.com", "http://192.168.1.2"],
)
async def test_bad_origin_rejected(core, origin) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(InvalidStatus) as exc:
        async with connect(url(core), origin=origin):
            pass
    assert exc.value.response.status_code == 403


async def test_good_origins_and_wrong_path(core) -> None:  # type: ignore[no-untyped-def]
    for origin in (
        "tauri://localhost",
        "http://localhost:1420",
        "http://127.0.0.1:5173",
    ):
        async with connect(url(core), origin=origin) as ws:
            assert (await hello(ws, core.ipc.token))["type"] == "welcome"
    with pytest.raises(InvalidStatus) as exc:
        async with connect(f"ws://127.0.0.1:{core.ipc.port}/other"):
            pass
    assert exc.value.response.status_code == 404


async def test_origin_allow_list() -> None:
    assert origin_allowed(None) and origin_allowed("null")
    assert origin_allowed("http://tauri.localhost") and origin_allowed(
        "https://tauri.localhost"
    )
    assert origin_allowed("http://localhost")
    assert not origin_allowed("https://localhost:3000")
    assert not origin_allowed("http://localhost:3000/x")


async def test_method_routing_and_event_fanout(core, tmp_path) -> None:  # type: ignore[no-untyped-def]
    async with (
        IPCClient(port=core.ipc.port, config_dir=tmp_path, client="orb") as c,
        IPCClient(port=core.ipc.port, config_dir=tmp_path, client="dashboard") as d,
    ):
        result = await c.call("assistant.send_text", {"text": "open spotify"})
        turn_id = result["turn_id"]
        _, start = await c.next_event("action.start")
        assert start["tool"] == "apps.open" and start["args"] == {"name": "Spotify"}
        for client in (c, d):  # both clients get the events
            _, payload = await client.next_event("brain.answer")
            assert payload == {"text": "Opening Spotify.", "turn_id": turn_id}
        assert (await c.call("state.get"))["orb"] in ("idle", "speaking", "thinking")
        assert await c.call("assistant.listen", {"on": True}) == {"ok": True}
        _, orb = await c.next_event("ui.orb_state")
        assert set(orb) == {"state", "level"}
        assert await c.call("ui.open_dashboard") == {"ok": True}
        await d.next_event("ui.open_dashboard")
        assert await c.call("overlay.step", {"direction": "next"}) == {"ok": True}
        assert await c.call("overlay.done", {"id": "draw_1"}) == {"ok": True}
        assert await c.call("assistant.cancel") == {"ok": True}


async def test_confirm_respond_over_ipc(core, tmp_path) -> None:  # type: ignore[no-untyped-def]
    async with IPCClient(port=core.ipc.port, config_dir=tmp_path) as c:
        await c.call("assistant.send_text", {"text": "delete it"})
        _, req = await c.next_event("guardian.confirm_request")
        assert req["tool"] == "files.delete" and req["needs_voice_or_click"] is True
        assert await c.call("confirm.respond", {"id": req["id"], "approved": True}) == {
            "ok": True
        }
        _, end = await c.next_event("action.end")
        assert end["ok"] is True
        with pytest.raises(IPCClientError) as exc:
            await c.call("confirm.respond", {"id": req["id"], "approved": True})
        assert exc.value.code == 4001


async def test_error_codes(core) -> None:  # type: ignore[no-untyped-def]
    async with connect(url(core)) as ws:
        await hello(ws, core.ipc.token, client="orb")

        async def send(obj) -> dict:  # type: ignore[no-untyped-def]
            await ws.send(obj if isinstance(obj, str) else json.dumps(obj))
            while True:
                msg = json.loads(await ws.recv())
                if msg["type"] != "event":
                    return msg

        assert (await send("{bad"))["error"]["code"] == 4001
        assert (await send([1, 2]))["error"]["code"] == 4001
        assert (await send({"type": "call", "method": "state.get"}))["error"][
            "code"
        ] == 4001
        assert (await send({"type": "call", "id": 1}))["error"]["code"] == 4001
        assert (
            await send({"type": "call", "id": 2, "method": "state.get", "params": [1]})
        )["error"]["code"] == 4001
        assert (await send({"type": "nope", "id": 3}))["error"]["code"] == 4001
        unknown = await send({"type": "call", "id": 4, "method": "fs.read"})
        assert unknown == {
            "type": "error",
            "id": 4,
            "error": {"code": 4040, "message": "unknown method fs.read"},
        }
        bad = await send(
            {
                "type": "call",
                "id": 5,
                "method": "assistant.send_text",
                "params": {"text": ""},
            }
        )
        assert bad["error"]["code"] == 4001
        bad = await send(
            {
                "type": "call",
                "id": 6,
                "method": "assistant.listen",
                "params": {"on": "yes"},
            }
        )
        assert bad["error"]["code"] == 4001
        bad = await send(
            {
                "type": "call",
                "id": 7,
                "method": "overlay.step",
                "params": {"direction": "up"},
            }
        )
        assert bad["error"]["code"] == 4001
        forbidden = await send(
            {
                "type": "call",
                "id": 8,
                "method": "keys.set",
                "params": {"provider": "openai", "key": SECRET},
            }
        )
        assert forbidden["error"]["code"] == 4003
        assert SECRET not in json.dumps(forbidden)
        assert await send({"type": "ping"}) == {"type": "pong"}
        ok = await send(
            {"type": "call", "id": 9, "method": "state.get", "params": None}
        )
        assert ok["type"] == "result" and ok["id"] == 9

        def broken() -> dict:
            raise RuntimeError("boom")

        core.ui_state = broken
        assert (await send({"type": "call", "id": 10, "method": "state.get"}))[
            "error"
        ] == {
            "code": 5000,
            "message": "internal error",
        }


async def test_keys_set_forwarded_never_echoed_or_logged(
    core, tmp_path, caplog
) -> None:  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG)
    frames: list[str] = []
    async with connect(url(core)) as ws:
        await hello(ws, core.ipc.token, client="dashboard")
        await ws.send(
            json.dumps(
                {
                    "type": "call",
                    "id": 1,
                    "method": "keys.set",
                    "params": {"provider": "openai", "key": SECRET},
                }
            )
        )
        while True:
            raw = await ws.recv()
            frames.append(raw)
            msg = json.loads(raw)
            if msg["type"] == "result":
                break
        assert msg["result"] == {"ok": True, "provider": "openai"}
        await asyncio.sleep(0.05)  # let any events flush
    assert core.hub.keys == {"openai": SECRET}
    assert all(SECRET not in f for f in frames)
    assert SECRET not in caplog.text

    async def failing(provider: str, key: str) -> None:
        raise RuntimeError(f"vault rejected {key}")

    core.hub.set_key = failing
    async with IPCClient(
        port=core.ipc.port, config_dir=tmp_path, client="dashboard"
    ) as d:
        with pytest.raises(IPCClientError) as exc:
            await d.call("keys.set", {"provider": "openai", "key": SECRET})
    assert exc.value.code == 5000 and SECRET not in str(exc.value)
    assert SECRET not in caplog.text


async def test_panic_over_ipc(core, tmp_path) -> None:  # type: ignore[no-untyped-def]
    async with IPCClient(port=core.ipc.port, config_dir=tmp_path) as c:
        assert await c.call("assistant.panic") == {"ok": True}
        await c.next_event("guardian.panic")
    assert core.guardian.is_halted
    health = core.health()
    assert health["halted"] and not health["ok"] and health["ipc_port"] == core.ipc.port


async def test_resume_over_ipc_clears_panic(core, tmp_path) -> None:  # type: ignore[no-untyped-def]
    async with IPCClient(port=core.ipc.port, config_dir=tmp_path) as c:
        await c.call("assistant.panic")
        await c.next_event("guardian.panic")
        assert core.guardian.is_halted
        assert await c.call("assistant.resume") == {"ok": True}
    assert not core.guardian.is_halted
    assert core.health()["halted"] is False


async def test_jsonable() -> None:
    from kairo.assistant.contracts import DrawCommand, DrawKind

    out = jsonable(
        {
            "c": [DrawCommand(DrawKind.ARROW, [1, 2], id="d1")],
            "b": b"x",
            "s": {1},
            "o": object,
        }
    )
    assert out["c"][0]["kind"] == "arrow" and out["c"][0]["id"] == "d1"
    assert out["b"] is None and out["s"] == [1] and isinstance(out["o"], str)

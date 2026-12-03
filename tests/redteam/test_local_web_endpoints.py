"""Red team: the loopback HTTP/WebSocket surface (``web.py`` + ``ipc.py``).

Found: ``/ws`` skipped the Host check (a rebound hostname with a ``null``
Origin could reach the handshake), and repeated ``Host``/``Origin``/token
headers crashed the handler with a 500 and a traceback instead of a refusal.
"""

from __future__ import annotations

import asyncio
import json
import re
from importlib import resources

import pytest
import pytest_asyncio
from websockets.asyncio.client import connect

from kairo.assistant.daemon import AssistantConfig, build_kairo

from ..assistant._fakes import (
    FakeGuardian,
    FakeProvider,
    FakeReflex,
    FakeVoice,
    ScriptedHub,
)


@pytest_asyncio.fixture
async def core(tmp_path):  # type: ignore[no-untyped-def]
    k = build_kairo(
        fake=True,
        config=AssistantConfig(port=0, config_dir=tmp_path),
        reflex=FakeReflex(),
        hub=ScriptedHub([]),
        guardian=FakeGuardian(),
        voice=FakeVoice(),
        providers=[FakeProvider(["apps.open"])],
        load_subsystems=False,
    )
    await k.start()
    yield k
    await k.stop()


async def raw(port: int, request: str) -> tuple[int, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request.encode("latin-1", "replace"))
    await writer.drain()
    data = await asyncio.wait_for(reader.read(65536), 5)
    writer.close()
    status = int(data.split(b" ", 2)[1]) if data else 0
    return status, data


def ws_upgrade(host: str, origin: str | None) -> str:
    lines = [
        "GET /ws HTTP/1.1",
        f"Host: {host}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
        "Sec-WebSocket-Version: 13",
    ]
    if origin is not None:
        lines.append(f"Origin: {origin}")
    return "\r\n".join(lines) + "\r\n\r\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", [None, "null", "http://127.0.0.1:1"])
async def test_ws_handshake_refuses_a_rebound_host(core, origin) -> None:  # type: ignore[no-untyped-def]
    port = core.ipc.port
    status, _ = await raw(port, ws_upgrade("rebind.attacker.example:%d" % port, origin))
    assert status == 403
    status, _ = await raw(port, ws_upgrade("127.0.0.1:%d" % port, origin))
    assert status == 101  # the real loopback name still works


@pytest.mark.asyncio
async def test_ws_with_real_client_still_authenticates(core) -> None:  # type: ignore[no-untyped-def]
    async with connect(f"ws://127.0.0.1:{core.ipc.port}/ws") as ws:
        await ws.send(json.dumps({"type": "hello", "token": core.ipc.token}))
        assert json.loads(await ws.recv())["type"] == "welcome"
    async with connect(f"ws://localhost:{core.ipc.port}/ws") as ws:
        await ws.send(json.dumps({"type": "hello", "token": "wrong"}))
        with pytest.raises(Exception):  # closed with 4401
            await asyncio.wait_for(ws.recv(), 2)


REPEATED = {
    "host": "GET /orb/ask?text=hi HTTP/1.1\r\nHost: evil.example\r\nHost: {h}\r\n"
    "X-Kairo-Token: {t}\r\n\r\n",
    "token": "GET /orb/ask?text=hi HTTP/1.1\r\nHost: {h}\r\n"
    "X-Kairo-Token: bad\r\nX-Kairo-Token: {t}\r\n\r\n",
    "origin": "GET /chat HTTP/1.1\r\nHost: {h}\r\nOrigin: http://evil.example\r\n"
    "Origin: http://localhost\r\n\r\n",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("which", sorted(REPEATED))
async def test_repeated_security_headers_are_refused_not_a_500(core, which) -> None:  # type: ignore[no-untyped-def]
    port = core.ipc.port
    req = REPEATED[which].format(h=f"127.0.0.1:{port}", t=core.ipc.token)
    status, body = await raw(port, req)
    assert status in (400, 403), body[:200]


@pytest.mark.asyncio
async def test_non_ascii_token_header_is_a_401_not_a_500(core) -> None:  # type: ignore[no-untyped-def]
    port = core.ipc.port
    req = (
        f"GET /orb/ask?text=hi HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
        "X-Kairo-Token: \xe9\xff\r\n\r\n"
    )
    status, _ = await raw(port, req)
    assert status == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query", ["token=%s", "text=hi&token=%s", "text=hi&X-Kairo-Token=%s"]
)
async def test_token_in_the_url_is_never_accepted(core, query) -> None:  # type: ignore[no-untyped-def]
    port = core.ipc.port
    q = query % core.ipc.token
    status, _ = await raw(
        port, f"GET /orb/ask?{q} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"
    )
    assert status == 401


@pytest.mark.asyncio
async def test_cross_origin_ask_is_refused_even_with_the_token(core) -> None:  # type: ignore[no-untyped-def]
    port = core.ipc.port
    req = (
        f"GET /orb/ask?text=hi HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
        f"Origin: http://evil.example\r\nX-Kairo-Token: {core.ipc.token}\r\n\r\n"
    )
    assert (await raw(port, req))[0] == 403


def test_chat_page_never_renders_model_text_as_html() -> None:
    """Every bubble, confirm card and key card is built with textContent.

    (Verified in Chromium by publishing ``<img onerror>``/``<script>``/``<svg
    onload>`` through brain.answer, confirm_request, blocked and key_request
    events: nothing executed and no element was injected.)
    """
    html = resources.files("kairo.assistant").joinpath("static/chat.html").read_text()
    script = html.split("<script>", 1)[1]
    for banned in (
        r"\.innerHTML",
        r"\.outerHTML",
        r"insertAdjacentHTML",
        r"document\.write",
        r"\beval\(",
        r"new Function",
        r"setTimeout\(\s*[\"']",
        r"\.srcdoc",
        r"createContextualFragment",
        r"DOMParser",
    ):
        assert not re.search(banned, script), banned

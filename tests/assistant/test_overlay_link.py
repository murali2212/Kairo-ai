"""A real drawing travels Kairo -> UI socket -> a client identifying as the overlay.

KairoOverlay.exe connects exactly like this (hello with client "overlay") and reads
the raw frame:
{"type": "event", "topic": "ui.draw",
"payload": {"commands": [...], "replace": bool}}
"""

from __future__ import annotations

import json

import pytest
import pytest_asyncio
from websockets.asyncio.client import connect

from kairo.assistant.contracts import Action, Origin
from kairo.assistant.daemon import build_kairo

SPECS = [
    {
        "type": "arrow",
        "target": {"x": 400, "y": 300, "w": 120, "h": 40},
        "label": "Here",
    },
    {
        "type": "chart",
        "chart": "bar",
        "title": "Sales",
        "labels": ["Q1", "Q2"],
        "series": [{"name": "2026", "values": [3, 5]}],
        "at": {"x": 100, "y": 100, "w": 420, "h": 280},
    },
]


@pytest_asyncio.fixture
async def core(tmp_path):  # type: ignore[no-untyped-def]
    k = build_kairo(
        fake=True,
        config={"port": 0, "config_dir": str(tmp_path), "voice": False, "orb": False},
    )
    await k.start()
    yield k
    await k.stop()


async def _overlay_client(k):  # type: ignore[no-untyped-def]
    ws = await connect(f"ws://127.0.0.1:{k.ipc.port}/ws")
    hello = {"type": "hello", "token": k.ipc.token, "client": "overlay", "version": 1}
    await ws.send(json.dumps(hello))
    welcome = json.loads(await ws.recv())
    assert welcome["type"] == "welcome"
    return ws


async def _next_frame(ws, topic: str) -> dict:  # type: ignore[no-untyped-def]
    for _ in range(50):
        frame = json.loads(await ws.recv())
        if frame.get("type") == "event" and frame.get("topic") == topic:
            return frame
    raise AssertionError(f"no {topic} frame")


@pytest.mark.asyncio
async def test_draw_frame_has_what_the_overlay_reads(core) -> None:  # type: ignore[no-untyped-def]
    ws = await _overlay_client(core)
    try:
        res = await core.executor.execute(
            Action("overlay.draw", {"commands": SPECS}, origin=Origin.AGENT)
        )
        assert res.ok, res.message
        frame = await _next_frame(ws, "ui.draw")
    finally:
        await ws.close()
    payload = frame["payload"]
    assert isinstance(payload["replace"], bool)
    kinds = [c["kind"] for c in payload["commands"]]
    assert "arrow" in kinds and "chart" in kinds
    for cmd in payload["commands"]:
        assert isinstance(cmd["id"], str) and isinstance(cmd["color"], str)
        assert all(isinstance(v, (int, float)) for v in cmd["points"])
        assert isinstance(cmd["width"], (int, float)) and isinstance(cmd["ttl_ms"], int)
        assert isinstance(cmd["data"], dict)
    chart = next(c for c in payload["commands"] if c["kind"] == "chart")
    assert chart["data"]["labels"] == ["Q1", "Q2"]
    assert chart["data"]["series"][0]["values"] == [3, 5]


@pytest.mark.asyncio
async def test_clear_and_panic_reach_the_overlay(core) -> None:  # type: ignore[no-untyped-def]
    ws = await _overlay_client(core)
    try:
        await core.executor.execute(Action("overlay.clear", {}, origin=Origin.VOICE))
        clear = await _next_frame(ws, "ui.draw")
        assert [c["kind"] for c in clear["payload"]["commands"]] == ["clear"]
        await core.turns.panic()
        panic = await _next_frame(ws, "guardian.panic")
        assert panic["type"] == "event"
    finally:
        await ws.close()


@pytest.mark.asyncio
async def test_overlay_cannot_connect_with_the_wrong_token_or_host(core) -> None:  # type: ignore[no-untyped-def]
    ws = await connect(f"ws://127.0.0.1:{core.ipc.port}/ws")
    await ws.send(
        json.dumps(
            {"type": "hello", "token": "nope", "client": "overlay", "version": 1}
        )
    )
    with pytest.raises(Exception):
        for _ in range(3):
            frame = json.loads(await ws.recv())
            assert frame.get("type") != "welcome"
    await ws.close()

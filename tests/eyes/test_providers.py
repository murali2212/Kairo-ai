# ruff: noqa: E501
"""Eyes tool providers: exact ui.draw payloads, teach-me flow, screen tools."""

from __future__ import annotations

import asyncio

import pytest

from kairo.assistant.bus import EventBus
from kairo.assistant.contracts import TOOL_CATALOG, Action, ToolProvider, Topic
from kairo.eyes import UnavailableCapture, build_providers
from kairo.eyes.capture import FakeCapture, FakeScene
from kairo.eyes.geometry import VirtualDesktop
from kairo.eyes.providers import OverlayProvider, ScreenProvider


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def _build(**kw):
    events: list[tuple[str, dict]] = []
    overlay, screen = build_providers(
        fake=True, publish=lambda t, p: events.append((t, p)), **kw
    )
    return overlay, screen, events


def test_build_providers_shape_and_specs():
    overlay, screen, _ = _build()
    assert isinstance(overlay, ToolProvider) and isinstance(screen, ToolProvider)
    names = [s.name for p in (overlay, screen) for s in p.specs()]
    assert names == ["overlay.draw", "overlay.clear", "screen.capture", "screen.ocr"]
    assert all(
        TOOL_CATALOG[n] is s
        for p in (overlay, screen)
        for n, s in zip(names, list(p.specs()))
        if n == s.name
    )
    with pytest.raises(ValueError):
        build_providers(platform="mac")  # type: ignore[arg-type]
    # The core passes its whole factory pool; unknown kwargs are ignored.
    assert len(build_providers(fake=True, guardian=object(), hub=None)) == 2


def test_build_providers_off_windows_is_unavailable(monkeypatch):
    import kairo.eyes as eyes

    monkeypatch.setattr(eyes.sys, "platform", "linux")
    overlay, screen = build_providers(platform="auto")
    assert isinstance(screen.capture, UnavailableCapture)
    assert screen.ocr is None
    assert overlay.desktop() == VirtualDesktop.single()


@pytest.mark.asyncio
async def test_draw_publishes_exact_protocol_payload():
    overlay, _, events = _build()
    res = await overlay.run(
        Action(
            "overlay.draw",
            {
                "commands": [
                    {
                        "kind": "box",
                        "points": [10, 20, 110, 70],
                        "id": "b1",
                        "color": "#F00",
                        "ttl_ms": 2000,
                    },
                    {"kind": "text", "points": [5, 5], "label": "hello", "id": "t1"},
                ]
            },
        )
    )
    assert res.ok, res.error
    assert res.output == {"ids": ["b1", "t1"], "count": 2, "replace": True}
    assert res.message == "Drew 2 items on screen."
    assert events == [
        (
            Topic.DRAW,
            {
                "commands": [
                    {
                        "id": "b1",
                        "kind": "box",
                        "points": [10, 20, 110, 70],
                        "label": "",
                        "color": "#ff0000",
                        "width": 4.0,
                        "ttl_ms": 2000,
                        "data": {},
                    },
                    {
                        "id": "t1",
                        "kind": "text",
                        "points": [5, 5],
                        "label": "hello",
                        "color": "#7c5cff",
                        "width": 4.0,
                        "ttl_ms": 0,
                        "data": {},
                    },
                ],
                "replace": True,
            },
        )
    ]
    assert events[0][0] == "ui.draw"


@pytest.mark.asyncio
async def test_draw_accepts_single_spec_and_replace_false():
    overlay, _, events = _build()
    res = await overlay.run(
        Action(
            "overlay.draw",
            {
                "commands": {"type": "circle", "target": [0, 0, 10, 10]},
                "replace": False,
            },
        )
    )
    assert res.ok and res.message == "Drew 1 item on screen."
    assert events[-1][1]["replace"] is False
    assert events[-1][1]["commands"][0]["kind"] == "circle"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "args",
    [
        {},
        {"commands": []},
        {"commands": "arrow"},
        {"commands": [{"type": "box"}]},
        {"commands": [{"kind": "box", "points": [0, 0, 1, 1]}], "replace": "yes"},
        {"commands": [{"type": "arrow", "target_text": "Nonexistent button"}]},
    ],
)
async def test_draw_errors_are_reported_not_raised(args):
    overlay, _, events = _build()
    res = await overlay.run(Action("overlay.draw", args))
    assert not res.ok and res.error.startswith("I couldn't draw that")
    assert events == []


@pytest.mark.asyncio
async def test_target_text_points_at_ocr_match():
    overlay, _, events = _build()
    res = await overlay.run(
        Action(
            "overlay.draw",
            {"commands": [{"type": "arrow", "target_text": "night light"}]},
        )
    )
    assert res.ok
    sx, sy, tx, ty = events[-1][1]["commands"][0]["points"]
    # Night light label is at x 240..460, y 220..264 (minus OCR padding).
    assert 230 <= tx <= 470 and 200 <= ty <= 290


@pytest.mark.asyncio
async def test_target_text_without_screen_provider():
    ov = OverlayProvider(None, VirtualDesktop.single)
    res = await ov.run(
        Action("overlay.draw", {"commands": [{"type": "box", "target_text": "x"}]})
    )
    assert not res.ok and "screen capture" in res.error
    res = await ov.run(
        Action(
            "overlay.draw",
            {
                "commands": [
                    {"type": "steps", "steps": [{"target_text": "x", "text": "y"}]}
                ]
            },
        )
    )
    assert not res.ok


@pytest.mark.asyncio
async def test_clear_and_active_tracking_with_ttl():
    clock = Clock()
    published = []
    ov = OverlayProvider(
        lambda t, p: published.append(p), VirtualDesktop.single, clock=clock
    )
    await ov.run(
        Action(
            "overlay.draw",
            {
                "commands": [
                    {"kind": "box", "points": [0, 0, 5, 5], "id": "a", "ttl_ms": 1000},
                    {"kind": "box", "points": [0, 0, 5, 5], "id": "b"},
                ]
            },
        )
    )
    assert ov.active_ids() == ["a", "b"]
    clock.t += 2
    assert ov.active_ids() == ["b"]
    res = await ov.run(Action("overlay.clear", {"ids": ["b"]}))
    assert res.ok and res.message == "Cleared 1 drawing(s)."
    assert published[-1] == {
        "commands": [
            {
                "id": published[-1]["commands"][0]["id"],
                "kind": "clear",
                "points": [],
                "label": "",
                "color": "#7c5cff",
                "width": 4.0,
                "ttl_ms": 0,
                "data": {"ids": ["b"]},
            }
        ],
        "replace": False,
    }
    assert ov.active_ids() == []
    res = await ov.run(Action("overlay.clear", {}))
    assert res.message == "Cleared the screen." and published[-1]["replace"] is True
    assert published[-1]["commands"][0]["data"] == {}


@pytest.mark.asyncio
async def test_async_publish_is_awaited():
    seen = []

    async def publish(topic, payload):
        await asyncio.sleep(0)
        seen.append(topic)

    overlay, _ = build_providers(fake=True, publish=publish)
    await overlay.run(
        Action("overlay.draw", {"commands": [{"type": "box", "target": [1, 1, 5, 5]}]})
    )
    assert seen == [Topic.DRAW]


@pytest.mark.asyncio
async def test_teach_me_flow_through_the_real_bus():
    bus = EventBus()
    draws: list[dict] = []

    async def on_draw(topic, payload):
        draws.append(payload)

    bus.subscribe(Topic.DRAW, on_draw)
    overlay, _ = build_providers(fake=True, publish=bus.publish, bus=bus)
    res = await overlay.run(
        Action(
            "overlay.draw",
            {
                "commands": [
                    {
                        "type": "steps",
                        "steps": [
                            {"target_text": "Night light", "text": "Open Night light"},
                            {"target": [980, 220, 1070, 264], "text": "Switch it on"},
                        ],
                    }
                ]
            },
        )
    )
    assert res.ok and res.output["total"] == 2
    await bus.drain()
    first = draws[-1]
    assert first["replace"] is True
    step = first["commands"][-1]
    assert step["kind"] == "step" and step["data"]["index"] == 1
    session = res.output["session"]
    assert step["id"] == f"{session}:1"

    bus.publish("overlay.step", {"direction": "next"})
    await bus.drain()
    assert draws[-1]["commands"][-1]["data"] == {
        "index": 2,
        "total": 2,
        "text": "Switch it on",
    }
    bus.publish("overlay.step", {"direction": "back"})
    await bus.drain()
    assert draws[-1]["commands"][-1]["data"]["index"] == 1
    assert await overlay.step("sideways") is False

    bus.publish("overlay.done", {"id": f"{session}:1"})
    await bus.drain()
    assert overlay.teach is None
    assert draws[-1]["commands"][0]["kind"] == "clear"
    assert await overlay.step("next") is False


@pytest.mark.asyncio
async def test_next_on_last_step_ends_session():
    overlay, _, events = _build()
    await overlay.run(
        Action(
            "overlay.draw",
            {
                "commands": [
                    {
                        "type": "steps",
                        "steps": [{"target": [10, 10, 50, 50], "text": "Only step"}],
                    }
                ]
            },
        )
    )
    assert await overlay.step("next") is True
    assert overlay.teach is None
    assert events[-1][1] == {
        "commands": [events[-1][1]["commands"][0]],
        "replace": True,
    }
    assert events[-1][1]["commands"][0]["kind"] == "clear"


@pytest.mark.asyncio
async def test_done_for_plain_drawing_forgets_it():
    overlay, _, _ = _build()
    await overlay.run(
        Action(
            "overlay.draw",
            {"commands": [{"kind": "box", "points": [0, 0, 5, 5], "id": "x1"}]},
        )
    )
    await overlay.on_ui_event("overlay.done", {"id": "x1"})
    assert overlay.active_ids() == []


@pytest.mark.asyncio
async def test_explain_plays_frames_and_clear_cancels():
    sleeps: list[float] = []
    gate = asyncio.Event()

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            await gate.wait()

    events = []
    scene = FakeScene.demo()
    ov = OverlayProvider(
        lambda t, p: events.append(p), FakeCapture(scene).desktop, sleep=fake_sleep
    )
    res = await ov.run(
        Action(
            "overlay.draw",
            {
                "commands": [
                    {
                        "type": "explain",
                        "frames": [
                            {
                                "say": "One",
                                "draw": [{"type": "box", "target": [0, 0, 10, 10]}],
                                "hold_ms": 500,
                            },
                            {
                                "say": "Two",
                                "draw": [
                                    {"type": "circle", "target": [50, 50, 90, 90]}
                                ],
                            },
                            {
                                "say": "Three",
                                "draw": [
                                    {"type": "label", "text": "3", "near": [300, 300]}
                                ],
                            },
                        ],
                    }
                ]
            },
        )
    )
    assert res.ok and res.output == {"say": ["One", "Two", "Three"], "frames": 3}
    for _ in range(5):
        await asyncio.sleep(0)
    assert [e["replace"] for e in events] == [True, False]
    assert sleeps == [0.5, 1.5]
    await ov.run(Action("overlay.clear", {}))
    gate.set()
    await asyncio.sleep(0)
    assert events[-1]["commands"][0]["kind"] == "clear"
    assert len(events) == 3  # the third frame never played


@pytest.mark.asyncio
async def test_desktop_failure_falls_back():
    def broken():
        raise RuntimeError("no display")

    ov = OverlayProvider(None, broken)
    assert ov.desktop() == VirtualDesktop.single()
    res = await ov.run(
        Action("overlay.draw", {"commands": [{"type": "box", "target": [1, 1, 5, 5]}]})
    )
    assert res.ok and ov.published[0][0] == "ui.draw"


@pytest.mark.asyncio
async def test_unknown_tool():
    overlay, screen, _ = _build()
    assert not (await overlay.run(Action("overlay.zap", {}))).ok
    assert not (await screen.run(Action("screen.zap", {}))).ok


@pytest.mark.asyncio
async def test_screen_capture_and_ocr_tools():
    _, screen, _ = _build()
    res = await screen.run(
        Action("screen.capture", {"target": "window", "window": "Settings"})
    )
    assert res.ok and res.output["width"] == 900 and res.output["png"][:4] == b"\x89PNG"
    assert res.message == "Captured the window (900x640)."
    res = await screen.run(
        Action(
            "screen.ocr",
            {"target": "region", "rect": [200, 100, 1200, 800], "find": "Display"},
        )
    )
    assert res.ok and res.output["matches"][0]["x"] >= 240
    assert "Night light" in res.output["text"]
    assert res.output["rect"] == {"x": 200.0, "y": 100.0, "w": 1000.0, "h": 700.0}
    for bad in (
        {"target": "region"},
        {"target": "moon"},
        {"target": "screen", "monitor": 7},
        {"target": "region", "rect": "x"},
    ):
        res = await screen.run(Action("screen.capture", bad))
        assert not res.ok and res.error


@pytest.mark.asyncio
async def test_screen_ocr_without_engine_and_unavailable_capture():
    sp = ScreenProvider(UnavailableCapture("no capture here"), None)
    res = await sp.run(Action("screen.ocr", {}))
    assert not res.ok and "OCR" in res.message
    res = await sp.run(Action("screen.capture", {}))
    assert not res.ok and res.error == "no capture here"
    for call in (sp.capture.capture_window(), sp.capture.capture_region(None)):
        with pytest.raises(Exception):
            await call
    with pytest.raises(Exception):
        await sp.find_text("x")

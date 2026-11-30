"""Scenarios on the simulated desktop: apps and window placement."""

from __future__ import annotations

import pytest

from kairo.hands.api import Rect, WindowState
from kairo.hands.fake import FakeDesktop

from .conftest import Hands

pytestmark = pytest.mark.asyncio

EXT_LEFT = Rect(1920, 0, 1280, 1392)
EXT_RIGHT = Rect(3200, 0, 1280, 1392)


async def test_spotify_left_chrome_right_on_external_then_undo(
    hands: Hands, desk: FakeDesktop
) -> None:
    spotify = desk.launch("Spotify")
    chrome = desk.launch("Google Chrome")
    before = {h: (w.rect, w.state) for h, w in desk.windows.items()}
    res = await hands.run(
        "windows.layout",
        items=[
            {"app": "spotify", "position": "left", "monitor": "external"},
            {"app": "chrome", "position": "right", "monitor": "external"},
        ],
    )
    assert res.ok and res.verified is True, res
    assert desk.windows[spotify.handle].rect == EXT_LEFT
    assert desk.windows[chrome.handle].rect == EXT_RIGHT
    assert "Spotify to the left half of the external monitor" in res.message
    assert "Google Chrome to the right half of the external monitor" in res.message
    undo = await hands.undo(res)
    assert undo.ok and undo.verified is True
    assert {h: (w.rect, w.state) for h, w in desk.windows.items()} == before


async def test_place_maximized_window_and_undo_restores_maximized(
    hands: Hands, desk: FakeDesktop
) -> None:
    win = desk.launch("Google Chrome")
    original = win.rect
    desk.set_state(win.handle, WindowState.MAXIMIZED)
    res = await hands.run("windows.place", app="active", position="right third")
    assert res.ok and res.verified
    assert win.state is WindowState.NORMAL
    assert win.rect == Rect(1280, 0, 640, 1152)  # laptop work area, right third
    assert res.message == "Moved Google Chrome to the right third of the laptop screen."
    undo = await hands.undo(res)
    assert undo.ok and undo.verified
    assert win.state is WindowState.MAXIMIZED and win.rect == Rect(0, 0, 1920, 1152)
    desk.set_state(win.handle, WindowState.NORMAL)
    assert win.rect == original  # the restore rect survived the round trip


async def test_place_full_maximizes_on_target_monitor(
    hands: Hands, desk: FakeDesktop
) -> None:
    win = desk.launch("Spotify")
    res = await hands.run("windows.place", app="Spotify", position="full", monitor=2)
    assert res.ok and res.verified
    assert win.state is WindowState.MAXIMIZED and win.rect == desk.monitors[1].work


async def test_place_explicit_rect_relative_to_monitor(
    hands: Hands, desk: FakeDesktop
) -> None:
    win = desk.launch("Google Chrome")
    res = await hands.run(
        "windows.place", app="chrome", position=[10, 20, 800, 600], monitor="external"
    )
    assert res.ok and res.verified and win.rect == Rect(1930, 20, 800, 600)


async def test_min_size_makes_verification_fail_honestly(
    hands: Hands, desk: FakeDesktop
) -> None:
    win = desk.launch("Spotify")  # min 800x600
    res = await hands.run("windows.place", app="spotify", position="top-left")
    assert res.ok and res.verified is False
    assert (win.rect.width, win.rect.height) == (960, 600)  # the app refused 576
    res = await hands.run("windows.place", app="spotify", position="top right quarter")
    assert res.verified is False and win.rect.x == 960


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"app": "spotify", "position": "left"}, "no_window"),
        ({"app": "photoshop", "position": "left"}, "no_window"),
        ({"app": "chrome", "position": "diagonal"}, "bad_args"),
        ({"app": "chrome"}, "bad_args"),
        ({"app": "chrome", "position": "left", "monitor": "projector"}, "not_found"),
        ({"app": "chrome", "position": "left", "monitor": "3"}, "not_found"),
    ],
)
async def test_place_errors(
    hands: Hands, desk: FakeDesktop, kwargs: dict[str, object], code: str
) -> None:
    desk.launch("Google Chrome")
    res = await hands.run("windows.place", **kwargs)
    assert not res.ok and res.error == code and res.message
    assert res.undo is None


async def test_no_active_window(hands: Hands) -> None:
    res = await hands.run("windows.place", app="active", position="left")
    assert res.error == "no_window" and res.message == "No window is active right now."


async def test_layout_partial_failure_keeps_undo(
    hands: Hands, desk: FakeDesktop
) -> None:
    chrome = desk.launch("Google Chrome")
    before = chrome.rect
    res = await hands.run(
        "windows.layout",
        items=[
            {"app": "chrome", "position": "left"},
            {"app": "slack", "position": "right"},
        ],
    )
    assert not res.ok and res.error == "failed" and res.verified is False
    assert "slack" in res.message.lower() and res.undo is not None
    await hands.undo(res)
    assert chrome.rect == before


async def test_layout_two_windows_of_same_app(hands: Hands, desk: FakeDesktop) -> None:
    a = desk.launch("Google Chrome")
    b = desk.launch("Google Chrome")
    res = await hands.run(
        "windows.layout",
        items=[
            {"app": "chrome", "position": "left", "monitor": "laptop"},
            {"app": "chrome", "position": "right", "monitor": "laptop"},
        ],
    )
    assert res.ok
    assert {desk.windows[a.handle].rect, desk.windows[b.handle].rect} == {
        Rect(0, 0, 960, 1152),
        Rect(960, 0, 960, 1152),
    }


async def test_layout_validation(hands: Hands) -> None:
    assert (await hands.run("windows.layout", items=[])).error == "bad_args"
    assert (await hands.run("windows.layout", items=["chrome"])).error == "bad_args"
    many = [{"app": "x", "position": "left"}] * 13
    assert (await hands.run("windows.layout", items=many)).error == "bad_args"
    res = await hands.run("windows.layout", items=[{"app": "nope", "position": "left"}])
    assert res.error == "failed" and res.undo is None


async def test_minimize_maximize_and_undo(hands: Hands, desk: FakeDesktop) -> None:
    win = desk.launch("Notepad")
    rect = win.rect
    res = await hands.run("windows.minimize", app="notepad")
    assert res.ok and res.verified and win.state is WindowState.MINIMIZED
    assert desk.focus is None
    undo = await hands.undo(res)
    assert undo.verified and win.state is WindowState.NORMAL and win.rect == rect
    res = await hands.run("windows.maximize", app="notepad")
    assert res.verified and win.rect == desk.monitors[0].work
    await hands.undo(res)
    assert win.state is WindowState.NORMAL and win.rect == rect


async def test_show_desktop_and_undo_restores_states_and_focus(
    hands: Hands, desk: FakeDesktop
) -> None:
    n = desk.launch("Notepad")
    c = desk.launch("Google Chrome")
    s = desk.launch("Spotify")
    desk.set_state(c.handle, WindowState.MAXIMIZED)
    desk.set_state(n.handle, WindowState.MINIMIZED)
    desk.activate(s.handle)
    snapshot = {h: (w.rect, w.state) for h, w in desk.windows.items()}
    res = await hands.run("windows.show_desktop")
    assert res.ok and res.verified
    assert all(w.state is WindowState.MINIMIZED for w in desk.windows.values())
    undo = await hands.undo(res)
    assert undo.ok and undo.verified
    assert {h: (w.rect, w.state) for h, w in desk.windows.items()} == snapshot
    assert desk.focus == s.handle


async def test_show_desktop_when_empty(hands: Hands) -> None:
    res = await hands.run("windows.show_desktop")
    assert res.ok and res.message == "The desktop is already clear."
    assert (await hands.undo(res)).message == "Nothing to bring back."


async def test_undo_after_window_closed_is_stale(
    hands: Hands, desk: FakeDesktop
) -> None:
    win = desk.launch("Spotify")
    res = await hands.run("windows.place", app="spotify", position="left")
    desk.close(win.handle)
    undo = await hands.undo(res)
    assert not undo.ok and undo.error == "stale"


async def test_windows_list(hands: Hands, desk: FakeDesktop) -> None:
    assert (await hands.run("windows.list")).output == []
    desk.launch("Spotify")
    w = desk.launch("Google Chrome")
    desk.move(w.handle, Rect(2000, 10, 800, 600))
    res = await hands.run("windows.list")
    assert res.message == "2 windows open."
    assert [r["app"] for r in res.output] == ["Google Chrome", "Spotify"]
    assert res.output[0]["monitor"] == "external monitor"
    assert res.output[0]["focused"] is True


# -- apps ------------------------------------------------------------------------------


async def test_open_launches_then_undo_closes(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("apps.open", name="spotify")
    assert res.ok and res.verified and res.message == "Opened Spotify."
    assert len(desk.running("Spotify")) == 1 and res.undo is not None
    undo = await hands.undo(res)
    assert undo.ok and undo.verified and desk.running("Spotify") == []
    assert desk.processes == {}


async def test_open_focuses_running_app_and_undo_switches_back(
    hands: Hands, desk: FakeDesktop
) -> None:
    spotify = desk.launch("Spotify")
    chrome = desk.launch("Google Chrome")
    res = await hands.run("apps.open", name="Spotify")
    assert res.message == "Switched to Spotify." and res.verified
    assert desk.focus == spotify.handle and len(desk.windows) == 2
    await hands.undo(res)
    assert desk.focus == chrome.handle


async def test_open_restores_minimized_app(hands: Hands, desk: FakeDesktop) -> None:
    win = desk.launch("Notepad")
    desk.set_state(win.handle, WindowState.MINIMIZED)
    res = await hands.run("apps.open", name="notepad")
    assert res.verified and win.state is WindowState.NORMAL


async def test_app_not_installed(hands: Hands) -> None:
    res = await hands.run("apps.open", name="Photoshop")
    assert not res.ok and res.error == "app_not_installed"
    assert res.message == "I couldn't find Photoshop on this PC."


async def test_ambiguous_app_name(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("apps.open", name="visual studio")
    assert not res.ok and res.error == "ambiguous"
    assert res.message == "Which one: Visual Studio 2022 and Visual Studio Code?"
    assert set(res.output["candidates"]) == {"Visual Studio Code", "Visual Studio 2022"}
    assert desk.windows == {}  # nothing was launched


async def test_close_app_and_dirty_notepad(hands: Hands, desk: FakeDesktop) -> None:
    desk.launch("Spotify")
    res = await hands.run("apps.close", name="spotify")
    assert res.ok and res.verified and desk.running("Spotify") == []
    pad = desk.launch("Notepad")
    pad.dirty = True
    res = await hands.run("apps.close", name="notepad")
    assert res.ok and res.verified is False and "save" in res.message
    assert desk.running("Notepad")
    res = await hands.run("apps.close", name="spotify")
    assert res.error == "no_window" and res.message == "Spotify isn't open."


async def test_close_portable_app_matched_by_window(
    hands: Hands, desk: FakeDesktop
) -> None:
    from kairo.hands.fake import FakeAppSpec

    spec = FakeAppSpec("PortableTool", "D:\\tools\\ptool.exe")
    desk.installed[spec.name] = spec
    desk.launch(spec.name)
    del desk.installed[spec.name]  # not in the Start menu any more
    res = await hands.run("apps.close", name="ptool")
    assert res.ok and res.verified


async def test_apps_list(hands: Hands, desk: FakeDesktop) -> None:
    assert (await hands.run("apps.list")).message == "No apps are open."
    desk.launch("Google Chrome")
    desk.launch("Google Chrome")
    desk.launch("Spotify")
    res = await hands.run("apps.list")
    assert res.message == "Open: Spotify and Google Chrome."
    chrome = next(r for r in res.output if r["app"] == "Google Chrome")
    assert chrome["windows"] == 2 and len(chrome["pids"]) == 1

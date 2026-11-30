"""Scenarios on the simulated desktop: system, media, web, clipboard, input, UIA,
shell, notifications and timers."""

from __future__ import annotations

import struct

import pytest

from kairo.hands.api import Rect
from kairo.hands.fake import FakeDesktop
from kairo.hands.urls import SearchResult

from .conftest import Hands

pytestmark = pytest.mark.asyncio


# -- volume / brightness / toggles ----------


async def test_volume_set_then_undo(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("system.volume", level=75)
    assert res.ok and res.verified and res.message == "Volume 75%."
    assert desk.volume == 75
    undo = await hands.undo(res)
    assert undo.ok and undo.verified and desk.volume == 40 and not desk.muted


@pytest.mark.parametrize(
    ("args", "level", "muted", "message"),
    [
        ({"delta": "+10"}, 50, False, "Volume 50%."),
        ({"delta": -50}, 0, False, "Volume 0%."),
        ({"level": "30%"}, 30, False, "Volume 30%."),
        ({"mute": True}, 40, True, "Muted."),
        ({"mute": "off"}, 40, False, "Unmuted, volume 40%."),
    ],
)
async def test_volume_variants(
    hands: Hands, desk: FakeDesktop, args: dict, level: int, muted: bool, message: str
) -> None:
    res = await hands.run("system.volume", **args)
    assert (desk.volume, desk.muted, res.message) == (level, muted, message)
    assert res.verified


async def test_raising_volume_unmutes_and_undo_remutes(
    hands: Hands, desk: FakeDesktop
) -> None:
    desk.muted = True
    res = await hands.run("system.volume", delta=5)
    assert not desk.muted and desk.volume == 45
    await hands.undo(res)
    assert desk.muted and desk.volume == 40


async def test_volume_errors_and_query(hands: Hands, desk: FakeDesktop) -> None:
    assert (await hands.run("system.volume")).message == "Volume is 40%."
    for bad in ({"level": 101}, {"level": "loud"}, {"level": True}, {"mute": "maybe"}):
        assert (await hands.run("system.volume", **bad)).error == "bad_args", bad
    desk.has_audio = False
    res = await hands.run("system.volume", level=10)
    assert res.error == "no_device" and "speaker" in res.message


async def test_brightness_and_unsupported(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("system.brightness", delta=-20)
    assert res.verified and desk.brightness == 50
    await hands.undo(res)
    assert desk.brightness == 70
    assert (await hands.run("system.brightness")).message == "Brightness is 70%."
    desk.brightness_supported = False
    res = await hands.run("system.brightness", level=10)
    assert res.error == "not_supported"


async def test_toggles_and_undo(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("system.toggle", setting="Wi-Fi", state="off")
    assert res.ok and res.verified and res.message == "Wi-Fi off."
    assert desk.toggles["wifi"] is False
    await hands.undo(res)
    assert desk.toggles["wifi"] is True
    res = await hands.run("system.toggle", setting="dark mode")
    assert desk.toggles["dark_mode"] is True and res.message == "Dark mode on."
    res = await hands.run("system.toggle", setting="light mode", state="on")
    assert desk.toggles["dark_mode"] is False
    res = await hands.run("system.toggle", setting="bluetooth", state="on")
    assert res.message == "Bluetooth is already on."


async def test_unsupported_toggle_opens_settings(
    hands: Hands, desk: FakeDesktop
) -> None:
    res = await hands.run("system.toggle", setting="night light", state="on")
    assert not res.ok and res.error == "not_supported"
    assert desk.opened_uris == ["ms-settings:nightlight"]
    assert "opened its settings" in res.message and desk.running("Settings")
    res = await hands.run("system.toggle", setting="do not disturb")
    assert desk.opened_uris[-1] == "ms-settings:focus"
    assert (await hands.run("system.toggle", setting="lava")).error == "bad_args"
    res = await hands.run("system.toggle", setting="wifi", state="sideways")
    assert res.error == "bad_args"


# -- power / screenshot / info ----------


async def test_power_and_lock(hands: Hands, desk: FakeDesktop) -> None:
    assert (await hands.run("system.lock")).message == "Locking the PC."
    assert desk.locked
    res = await hands.run("system.power", action="Shut down")
    assert res.message == "Shutting down." and desk.power_log == ["lock", "shutdown"]
    await hands.run("system.power", action="lock")
    assert desk.power_log[-1] == "lock"
    assert (await hands.run("system.power", action="explode")).error == "bad_args"


async def test_screenshot_targets(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("system.screenshot")
    assert res.ok and res.verified
    path = res.output["path"]
    assert (
        path == "C:\\Users\\Owner\\Pictures\\Screenshots\\Kairo 2026-01-05 093000.png"
    )
    data = desk.fs.read_bytes(path)
    assert data.startswith(b"\x89PNG") and struct.unpack(">II", data[16:24]) == (
        4480 // 16,
        1440 // 16,
    )
    assert (await hands.run("system.screenshot", target="window")).error == "no_window"
    win = desk.launch("Notepad")
    res = await hands.run("system.screenshot", target="window")
    assert res.output["rect"] == win.rect.as_list()
    res = await hands.run("system.screenshot", target="region", region=[0, 0, 320, 160])
    assert res.output["rect"] == [0, 0, 320, 160]
    assert (await hands.run("system.screenshot", target="region")).error == "bad_args"
    res = await hands.run("system.screenshot", target="region", region="x")
    assert res.error == "bad_args"
    assert (await hands.run("system.screenshot", target="moon")).error == "bad_args"


@pytest.mark.parametrize(
    ("what", "message"),
    [
        (None, "It's 9:30 AM."),
        ("date", "It's Monday, January 5, 2026."),
        ("battery", "Battery 80%, charging."),
        ("cpu", "CPU at 12%."),
        ("RAM", "Memory 45% used (7.2 of 16.0 GB)."),
        ("disk", "Disk C: 120 GB free of 512 GB."),
        ("internet", "Connected to HomeWiFi."),
        ("uptime", "Up for 3 hours 5 minutes."),
        ("os", "Windows 11 24H2."),
    ],
)
async def test_system_info(hands: Hands, what: str | None, message: str) -> None:
    args = {"what": what} if what else {}
    res = await hands.run("system.info", **args)
    assert res.ok and res.message == message


async def test_system_info_offline_and_bad(hands: Hands, desk: FakeDesktop) -> None:
    desk.toggles["wifi"] = False
    assert (await hands.run("system.info", what="network")).message == "You're offline."
    assert (await hands.run("system.info", what="horoscope")).error == "bad_args"


# -- media ----------


async def test_media_controls_and_now_playing(hands: Hands, desk: FakeDesktop) -> None:
    assert (await hands.run("media.now_playing")).message == "Nothing is playing."
    res = await hands.run("media.control", command="pause")
    assert res.ok and res.verified is None  # nothing to verify against
    desk.play_music(
        "Spotify", [("Blinding Lights", "The Weeknd"), ("Levitating", "Dua Lipa")]
    )
    res = await hands.run("media.now_playing")
    assert res.message == "Blinding Lights by The Weeknd on Spotify."
    res = await hands.run("media.control", command="pause")
    assert res.verified and res.message == "Paused."
    res = await hands.run("media.control", command="Play/Pause")
    assert res.verified and desk.media[0].status == "playing"
    res = await hands.run("media.control", command="skip")
    assert res.verified and res.message == "Skipped: Levitating by Dua Lipa on Spotify."
    res = await hands.run("media.control", command="previous")
    assert res.verified and desk.media[0].index == 0
    await hands.run("media.control", command="pause")
    res = await hands.run("media.now_playing")
    assert res.message.endswith("(paused).")
    res = await hands.run("media.control", command="play")
    assert res.verified and res.message.startswith("Playing: Blinding Lights")
    assert (await hands.run("media.control", command="rewind")).error == "bad_args"


async def test_media_play_services(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("media.play", query="Blinding Lights")
    assert res.output["uri"] == "spotify:search:Blinding%20Lights"
    assert (
        desk.running("Spotify")
        and res.message == "Searching Spotify for Blinding Lights."
    )
    res = await hands.run("media.play", query="lofi beats", service="youtube")
    assert (
        desk.opened_uris[-1]
        == "https://www.youtube.com/results?search_query=lofi+beats"
    )
    del desk.installed["Spotify"]
    res = await hands.run("media.play", query="x")
    assert res.output["service"] == "youtube"
    assert (await hands.run("media.play", query="x", service="spotify")).error == (
        "app_not_installed"
    )
    assert (
        await hands.run("media.play", query="x", service="tidal")
    ).error == "bad_args"


# -- web ----------


async def test_web_open_and_search(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("web.open", url="youtube")
    assert res.ok and res.message == "Opening www.youtube.com."
    assert desk.opened_uris == ["https://www.youtube.com"] and desk.running(
        "Microsoft Edge"
    )
    res = await hands.run("web.open", url="javascript:alert(1)")
    assert res.error == "bad_args" and desk.opened_uris == ["https://www.youtube.com"]
    desk.web_results["kairo ai"] = [SearchResult("Kairo", "https://k.example", "hi")]
    res = await hands.run("web.search", query="Kairo  AI")
    assert (
        res.message == "Top result: Kairo."
        and res.output[0]["url"] == "https://k.example"
    )
    res = await hands.run("web.search", query="nothing here")
    assert res.ok and res.output == []


async def test_web_search_failures(desk: FakeDesktop) -> None:
    async def broken(query: str, limit: int) -> list[SearchResult]:
        raise ConnectionError("offline")

    hands = Hands(desk, search=broken)
    res = await hands.run("web.search", query="x")
    assert res.error == "unavailable" and "offline" not in res.message
    assert (await hands.run("web.search", query="q" * 501)).error == "bad_args"


# -- clipboard / input / uia ----------


async def test_clipboard_round_trip_and_undo(hands: Hands, desk: FakeDesktop) -> None:
    assert (await hands.run("clipboard.read")).message == "The clipboard has no text."
    desk.clipboard = "old"
    res = await hands.run("clipboard.write", text="new text")
    assert res.verified and desk.clipboard == "new text"
    assert (await hands.run("clipboard.read")).output == "new text"
    await hands.undo(res)
    assert desk.clipboard == "old"
    desk.clipboard = None
    res = await hands.run("clipboard.write", text="x")
    undo = await hands.undo(res)
    assert undo.verified and desk.clipboard is None
    assert (await hands.run("clipboard.write")).error == "bad_args"


async def test_type_into_notepad_and_find_it_with_uia(
    hands: Hands, desk: FakeDesktop
) -> None:
    await hands.run("apps.open", name="notepad")
    res = await hands.run("input.type", text="Hello\nWorld 👋")
    assert res.ok and res.output == {"chars": 13}
    found = await hands.run("uia.find", app="notepad", query="role:document")
    assert found.ok and found.output[0]["value"] == "Hello\nWorld 👋"
    assert desk.running("Notepad")[0].title.startswith("*")
    assert (await hands.run("input.type", text="")).error == "bad_args"


async def test_hotkeys(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("input.hotkey", keys="ctrl+shift+s")
    assert res.message == "Pressed Ctrl+Shift+S." and desk.chords == ["ctrl+shift+s"]
    res = await hands.run("input.hotkey", keys="ctrl+alt+del")
    assert res.error == "bad_args" and desk.chords == ["ctrl+shift+s"]


async def test_calculator_via_uia_and_clicks(hands: Hands, desk: FakeDesktop) -> None:
    await hands.run("apps.open", name="calculator")
    seven = (await hands.run("uia.find", app="calculator", query="=Seven")).output
    assert len(seven) == 1 and seven[0]["automation_id"] == "num7Button"
    plus = (await hands.run("uia.find", app="calc", query="id:plusButton")).output[0]
    two = (await hands.run("uia.find", app="calc", query="Two button")).output[0]
    equals = (await hands.run("uia.find", app="calc", query="Equals")).output[0]
    assert (
        await hands.run("uia.invoke", element=seven[0]["ref"])
    ).message == "Pressed Seven."
    await hands.run("uia.invoke", element=plus["ref"])
    res = await hands.run("input.click", element=two["ref"])  # a real click
    assert res.ok and res.message == "Clicked Two."
    x, y = Rect.from_seq(equals["rect"]).center
    await hands.run("input.click", x=x, y=y)
    display = (
        await hands.run("uia.find", app="calc", query="id:CalculatorResults")
    ).output
    assert display[0]["name"] == "Display is 9"


async def test_uia_errors_and_values(hands: Hands, desk: FakeDesktop) -> None:
    win = desk.launch("Settings")
    box = (await hands.run("uia.find", app="settings", query="edit")).output[0]
    res = await hands.run("uia.invoke", element=box["ref"], value="bluetooth")
    assert res.ok and res.verified and res.message == "Filled in Find a setting."
    toggle = (await hands.run("uia.find", app="settings", query="checkbox")).output[0]
    res = await hands.run("uia.invoke", element=toggle["ref"])
    assert res.output["pattern"] == "toggle"
    res = await hands.run("uia.invoke", element=toggle["ref"], value="x")
    assert res.error == "not_supported"
    assert (await hands.run("uia.find", app="settings", query="zzz")).output == []
    assert (await hands.run("uia.invoke", element="garbage")).error == "bad_args"
    desk.close(win.handle)
    assert (await hands.run("uia.invoke", element=box["ref"])).error == "stale"
    assert (await hands.run("input.click", element=box["ref"])).error == "stale"


async def test_click_validation(hands: Hands, desk: FakeDesktop) -> None:
    assert (await hands.run("input.click", x=10)).error == "bad_args"
    assert (await hands.run("input.click", x=99999, y=5)).error == "bad_args"
    assert (await hands.run("input.click", x=5, y=5, button="side")).error == "bad_args"
    res = await hands.run("input.click", x=5, y=5, button="right", count=2)
    assert res.ok and res.message == "Right-clicked 5,5."
    assert desk.clicks == [(5, 5, "right", 2)]


# -- shell / notify / timer ----------


async def test_shell_run(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("shell.run", command="Write-Output 'hello'", cwd="Documents")
    assert res.ok and res.message == "Done: hello" and res.output["exit_code"] == 0
    assert desk.shell_log[-1] == ("Write-Output 'hello'", "C:\\Users\\Owner\\Documents")
    res = await hands.run("shell.run", command="Get-Nope")
    assert res.error == "failed" and "not recognized" in res.message
    res = await hands.run("shell.run", command="Start-Sleep 99", timeout=2)
    assert res.error == "timeout" and res.message == "It timed out after 2 s."
    assert (
        await hands.run("shell.run", command="x", cwd="Nowhere")
    ).error == "not_found"
    assert (await hands.run("shell.run", command="x", timeout=999)).error == "bad_args"
    assert (await hands.run("shell.run", command="")).error == "bad_args"


async def test_toast_and_timer(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("notify.toast", title="Hi", body="There")
    assert res.ok and desk.notifications == [("Hi", "There")]
    res = await hands.run("timer.set", seconds=300, label="Tea")
    assert res.message == "Tea timer set for 5 minutes."
    timers = next(p for p in hands.providers if p.group == "timer").timers
    fired = []
    timers.hooks.append(lambda t: fired.append(t.label))
    assert [t.label for t in timers.active()] == ["Tea"]
    await desk.advance(299)
    assert desk.notifications == [("Hi", "There")]
    await desk.advance(1)
    assert desk.notifications[-1] == ("Tea", "Time's up.") and fired == ["Tea"]
    assert timers.active() == []
    res = await hands.run("timer.set", seconds=3700)
    assert res.message == "Timer set for 1 hour 1 minute."
    assert timers.cancel(res.output["id"]) and not timers.cancel(res.output["id"])
    await desk.advance(4000)
    assert len(desk.notifications) == 2
    assert (await hands.run("timer.set")).error == "bad_args"
    assert (await hands.run("timer.set", seconds=0)).error == "bad_args"

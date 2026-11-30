"""Pure parts of the Windows driver, exercised on any OS."""

from __future__ import annotations

import base64
import json
import sys
import time
from xml.etree import ElementTree

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.hands.api import AppEntry, HandsError
from kairo.hands.keys import Chord, plan_text
from kairo.hands.sysinfo import PsutilInfo, parse_wlan_ssid, windows_name
from kairo.hands.windows.apps import apps_folder_argv, parse_start_apps
from kairo.hands.windows.devices import parse_netsh_interfaces
from kairo.hands.windows.input import INPUT_KEYBOARD, key_inputs
from kairo.hands.windows.media_notify import (
    TOAST_AUMID,
    WinRTMedia,
    app_from_aumid,
    toast_script,
    toast_xml,
)
from kairo.hands.windows.shell import encode_powershell, powershell_argv, run_process
from kairo.hands.windows.win32 import display_number


def test_parse_start_apps() -> None:
    payload = json.dumps(
        [
            {
                "name": "Google Chrome",
                "id": "Chrome",
                "lnk": "C:\\x\\Google Chrome.lnk",
                "exe": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
            },
            {"name": "Spotify", "id": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"},
            {"name": "Uninstall Foo", "id": "x"},
            {"name": "", "id": "y"},
            "junk",
        ]
    )
    apps = parse_start_apps(payload)
    assert [a.name for a in apps] == ["Google Chrome", "Spotify"]
    assert apps[0].exe_stem == "chrome" and apps[1].exe == ""
    single = parse_start_apps(json.dumps({"name": "Notepad", "id": "n"}))
    assert single == [AppEntry("Notepad", "n")]
    assert parse_start_apps("") == [] and parse_start_apps("{}") == []
    with pytest.raises(ValueError):
        parse_start_apps("not json")


def test_apps_folder_argv() -> None:
    aumid = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
    assert apps_folder_argv(aumid) == ["explorer.exe", "shell:AppsFolder\\" + aumid]
    desktop = "{6D809377-6AF0-444B-8957-A3773F02200E}\\Google\\Chrome\\chrome.exe"
    assert apps_folder_argv(desktop)[1].endswith("chrome.exe")
    for bad in ("", "-x", "a;b", 'a"b', "a&b|c"):
        with pytest.raises(HandsError):
            apps_folder_argv(bad)


def test_powershell_argv_encodes_without_quoting() -> None:
    script = "Write-Output 'it''s \"quoted\" $env:X; rm -rf'"
    argv = powershell_argv(script)
    assert argv[:4] == [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
    ]
    assert argv[-2] == "-EncodedCommand"
    decoded = base64.b64decode(argv[-1]).decode("utf-16-le")
    assert decoded.endswith(script) and "OutputEncoding" in decoded
    assert encode_powershell(script) == argv[-1]
    assert set(argv[-1]) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
    )


def test_run_process_captures_and_limits() -> None:
    res = run_process(
        [
            sys.executable,
            "-c",
            "import sys; print('x'*100); print('err', file=sys.stderr); sys.exit(3)",
        ],
        limit=10,
    )
    assert res.exit_code == 3 and res.stdout == "x" * 10 and res.truncated
    assert res.stderr.strip() == "err" and not res.timed_out


def test_run_process_timeout_kills_tree() -> None:
    code = (
        "import subprocess, sys, time; "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        "time.sleep(30)"
    )
    start = time.monotonic()
    res = run_process([sys.executable, "-c", code], timeout=0.7)
    assert res.timed_out and res.exit_code is None
    assert time.monotonic() - start < 10


def test_run_process_missing_exe_and_cwd(tmp_path) -> None:  # type: ignore[no-untyped-def]
    res = run_process(["definitely-not-a-real-binary-kairo"])
    assert res.exit_code is None and "could not start" in res.stderr
    res = run_process(
        [sys.executable, "-c", "import os; print(os.getcwd())"], cwd=str(tmp_path)
    )
    assert res.stdout.strip() == str(tmp_path)


def _xml_safe(s: str) -> str:
    return "".join(
        c
        for c in s
        if c in "\t\n\r"
        or (ord(c) >= 32 and not 0xD800 <= ord(c) <= 0xDFFF and c not in "\ufffe\uffff")
    )


@given(st.text(max_size=80), st.text(max_size=80))
def test_toast_xml_is_well_formed(title: str, body: str) -> None:
    title, body = _xml_safe(title), _xml_safe(body)
    title, body = (t.replace("\r\n", "\n").replace("\r", "\n") for t in (title, body))
    root = ElementTree.fromstring(toast_xml(title, body))
    texts = [t.text or "" for t in root.iter("text")]
    assert texts[0] == title
    if body:
        assert texts[1] == body


def test_toast_script_carries_xml_as_base64() -> None:
    xml = toast_xml("Hi '; rm", "Body")
    script = toast_script(xml)
    b64 = script.split("FromBase64String('")[1].split("'")[0]
    assert base64.b64decode(b64).decode() == xml
    assert TOAST_AUMID in script and "rm" not in script.replace(b64, "")


@pytest.mark.parametrize(
    ("aumid", "name"),
    [
        ("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", "Spotify"),
        ("Spotify.exe", "Spotify"),
        ("C:\\Apps\\vlc.exe", "vlc"),
        ("", ""),
    ],
)
def test_app_from_aumid(aumid: str, name: str) -> None:
    assert app_from_aumid(aumid) == name


def test_winrt_media_falls_back_to_media_keys() -> None:
    class Keys:
        def __init__(self) -> None:
            self.pressed: list[Chord] = []

        def press_chords(self, chords: list[Chord]) -> None:
            self.pressed += chords

    keys = Keys()
    media = WinRTMedia(keys)
    media.command("next")  # winrt is not installed here -> media key
    assert keys.pressed == [Chord((), "nexttrack")]
    assert media.info() is None
    with pytest.raises(HandsError):
        media.command("rewind")


def test_parse_netsh_and_wlan() -> None:
    text = (
        "Admin State    State          Type             Interface Name\n"
        "-------------------------------------------------------------------------\n"
        "Enabled        Connected      Dedicated        Wi-Fi 2\n"
        "Disabled       Disconnected   Dedicated        Ethernet\n"
    )
    rows = parse_netsh_interfaces(text)
    assert rows == [
        {
            "admin": "Enabled",
            "state": "Connected",
            "type": "Dedicated",
            "name": "Wi-Fi 2",
        },
        {
            "admin": "Disabled",
            "state": "Disconnected",
            "type": "Dedicated",
            "name": "Ethernet",
        },
    ]
    wlan = "    Name : Wi-Fi\n    SSID                   : Home Net 5G\n    BSSID : aa"
    assert parse_wlan_ssid(wlan) == "Home Net 5G" and parse_wlan_ssid("") is None


def test_windows_name_and_display_number() -> None:
    assert windows_name("10", 22631) == "Windows 11"
    assert windows_name("10", 19045) == "Windows 10"
    assert display_number("\\\\.\\DISPLAY12") == 12 and display_number("x") is None


def test_key_inputs_structures() -> None:
    inputs = key_inputs(plan_text("é"))
    assert len(inputs) == 2 and inputs[0].type == INPUT_KEYBOARD
    assert inputs[0].u.ki.wScan == ord("é") and inputs[1].u.ki.dwFlags & 2


@pytest.mark.parametrize(
    "what", ["battery", "cpu", "memory", "disk", "network", "uptime", "os"]
)
def test_psutil_info_shapes(what: str) -> None:
    data = PsutilInfo(wifi_name=lambda: "Lab").info(what)
    assert isinstance(data, dict) and data
    if what == "memory":
        assert 0 < data["used_gb"] <= data["total_gb"]
    if what == "network" and data["connected"]:
        assert data["name"] == "Lab"


def test_psutil_info_rejects_unknown() -> None:
    with pytest.raises(HandsError):
        PsutilInfo().info("horoscope")

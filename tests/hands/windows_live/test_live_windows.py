"""Real-desktop smoke tests (GitHub Actions windows-latest and the owner's laptop).

They only touch things they create (a Notepad window, a temp file) and put
back what they change (clipboard, volume).
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from typing import Any, Iterator

import pytest

from kairo.assistant.contracts import UNDO_ARG, Action, ActionResult

pytestmark = [pytest.mark.windows_only]


class Live:
    def __init__(self) -> None:
        from kairo.hands import build_providers

        self.providers = build_providers(platform="windows")
        self.routes = {s.name: p for p in self.providers for s in p.specs()}

    def run(self, tool: str, **args: Any) -> ActionResult:
        return asyncio.run(self.routes[tool].run(Action(tool=tool, args=args)))

    def undo(self, result: ActionResult) -> ActionResult:
        assert result.undo is not None
        tok = result.undo
        return asyncio.run(
            self.routes[tok.tool].run(Action(tool=tok.tool, args={UNDO_ARG: tok.data}))
        )


@pytest.fixture(scope="module")
def live() -> Live:
    if sys.platform != "win32":
        pytest.skip("Windows only")
    return Live()


def _notepad_pids() -> set[int]:
    import psutil

    return {
        p.pid
        for p in psutil.process_iter(["name"])
        if (p.info["name"] or "").lower() == "notepad.exe"
    }


@pytest.fixture
def notepad_cleanup() -> Iterator[None]:
    before = _notepad_pids()
    yield
    import psutil

    for pid in _notepad_pids() - before:
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            pass


def test_app_index_finds_notepad() -> None:
    from kairo.hands import build_app_index

    index = build_app_index(
        platform="windows", cache_path=os.path.join(tempfile.mkdtemp(), "apps.json")
    )
    assert index.refresh() > 0
    assert "notepad" in (index.resolve("notepad") or "").lower()


def test_notepad_launch_place_verify_close(live: Live, notepad_cleanup: None) -> None:
    opened = live.run("apps.open", name="notepad")
    assert opened.ok, opened.message
    assert opened.verified, "no Notepad window appeared"
    placed = live.run("windows.place", app="notepad", position="left")
    assert placed.ok and placed.verified, placed
    back = live.undo(placed)
    assert back.ok, back.message
    found = live.run("uia.find", app="notepad", query="edit")
    found_doc = live.run("uia.find", app="notepad", query="document")
    rows = (found.output or []) + (found_doc.output or [])
    assert rows, "Notepad's text area not found via UI Automation"
    closed = live.run("apps.close", name="notepad")
    assert closed.ok and closed.verified, closed.message


def test_clipboard_round_trip(live: Live) -> None:
    text = f"kairo-live-{time.time()}"
    res = live.run("clipboard.write", text=text)
    assert res.ok and res.verified
    assert live.run("clipboard.read").output == text
    assert live.undo(res).ok


def test_temp_file_to_recycle_bin_and_back(live: Live) -> None:
    pytest.importorskip("send2trash")
    folder = tempfile.mkdtemp(prefix="kairo-live-", dir=os.path.expanduser("~"))
    path = os.path.join(folder, "recycle-me.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("bye")
    res = live.run("files.delete", paths=[path])
    assert res.ok and res.verified and not os.path.exists(path), res.message
    back = live.undo(res)
    assert back.ok, back.message
    with open(path, encoding="utf-8") as fh:
        assert fh.read() == "bye"
    os.remove(path)
    os.rmdir(folder)


def test_volume_read_and_restore(live: Live) -> None:
    pytest.importorskip("pycaw")
    now = live.run("system.volume")
    if now.error in ("no_device", "unavailable"):
        pytest.skip(f"no audio endpoint: {now.message}")
    assert now.ok
    level = now.output["level"]
    res = live.run(
        "system.volume", level=max(0, level - 7) if level > 10 else level + 7
    )
    assert res.ok and res.verified
    back = live.undo(res)
    assert back.ok and back.verified
    assert live.run("system.volume").output["level"] == level


def test_toast_smoke(live: Live) -> None:
    res = live.run("notify.toast", title="Kairo test", body="Live toast smoke test")
    assert res.ok, res.message


def test_shell_run(live: Live) -> None:
    res = live.run("shell.run", command="Write-Output ('kai' + 'ro')")
    assert res.ok and res.output["stdout"].strip() == "kairo", res.output

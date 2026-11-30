"""Backend-protocol adapters over :class:`~kairo.hands.fake.sim.FakeDesktop`."""

from __future__ import annotations

import ntpath
import struct
import zlib
from typing import Any, Mapping, Optional, Sequence

from kairo.hands.api import (
    AppEntry,
    AudioState,
    ErrorCode,
    HandsBackend,
    HandsError,
    MediaInfo,
    Monitor,
    ProcessInfo,
    Rect,
    ShellResult,
    UiaQuery,
    UIElement,
    WindowInfo,
    WindowState,
    not_supported,
)
from kairo.hands.fake.sim import FakeDesktop, FakeWindow, UiaNode
from kairo.hands.keys import Chord
from kairo.hands.settings import SETTINGS_URIS
from kairo.hands.uia_query import element_matches, make_ref, parse_ref


class _Windows:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def _win(self, handle: int) -> FakeWindow:
        win = self.d.windows.get(handle)
        if win is None:
            raise HandsError(ErrorCode.NO_WINDOW, "That window is gone.")
        return win

    def _info(self, w: FakeWindow) -> WindowInfo:
        return WindowInfo(
            w.handle,
            w.title,
            w.spec.name,
            w.spec.exe,
            w.pid,
            w.rect,
            w.state,
            focused=self.d.focus == w.handle,
        )

    def monitors(self) -> list[Monitor]:
        return list(self.d.monitors)

    def list_windows(self) -> list[WindowInfo]:
        return [self._info(self.d.windows[h]) for h in self.d.zorder]

    def get_window(self, handle: int) -> Optional[WindowInfo]:
        w = self.d.windows.get(handle)
        return self._info(w) if w else None

    def foreground(self) -> Optional[int]:
        return self.d.focus

    def move(self, handle: int, rect: Rect) -> None:
        self._win(handle)
        self.d.move(handle, rect)

    def set_state(self, handle: int, state: WindowState) -> None:
        self._win(handle)
        self.d.set_state(handle, state)

    def get_placement(self, handle: int) -> dict[str, Any]:
        w = self._win(handle)
        normal = w.normal_rect or w.rect
        return {
            "state": w.state.value,
            "normal_rect": normal.as_list(),
            "restore_maximized": w.restore_maximized,
        }

    def set_placement(self, handle: int, placement: Mapping[str, Any]) -> None:
        w = self._win(handle)
        state = WindowState(placement["state"])
        normal = Rect.from_seq(placement["normal_rect"])
        self.d.set_state(handle, WindowState.NORMAL)
        w.rect = w.normal_rect = normal
        if state is not WindowState.NORMAL:
            if state is WindowState.MINIMIZED and placement.get("restore_maximized"):
                self.d.set_state(handle, WindowState.MAXIMIZED)
            self.d.set_state(handle, state)

    def focus(self, handle: int) -> bool:
        self._win(handle)
        self.d.activate(handle)
        return True

    def close(self, handle: int) -> None:
        self._win(handle)
        self.d.close(handle)


class _Apps:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def installed_apps(self) -> list[AppEntry]:
        return [AppEntry(s.name, s.aumid, s.exe) for s in self.d.installed.values()]

    def launch(self, app: AppEntry) -> None:
        if app.name not in self.d.installed:
            raise HandsError(
                ErrorCode.APP_NOT_INSTALLED, f"{app.name} isn't installed."
            )
        self.d.launch(app.name)

    def processes(self) -> list[ProcessInfo]:
        return [
            ProcessInfo(pid, ntpath.basename(s.exe), s.exe)
            for pid, s in sorted(self.d.processes.items())
        ]


class _Launcher:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def _maybe_launch(self, name: str, title: str = "") -> None:
        if name in self.d.installed:
            self.d.launch(name, title=title)

    def open_uri(self, uri: str) -> None:
        self.d.opened_uris.append(uri)
        scheme = uri.split(":", 1)[0].lower()
        if scheme == "spotify":
            self._maybe_launch("Spotify")
        elif scheme in ("http", "https"):
            self._maybe_launch(self.d.default_browser)
        elif scheme == "ms-settings":
            self._maybe_launch("Settings")

    def open_path(self, path: str) -> None:
        if not self.d.fs.exists(path):
            raise FileNotFoundError(path)
        self.d.fs.opened.append(path)
        if path.lower().endswith((".txt", ".log", ".md")):
            self._maybe_launch("Notepad", f"{ntpath.basename(path)} - Notepad")

    def open_folder(self, path: str) -> None:
        st = self.d.fs.stat(path)
        if st is None or not st.is_dir:
            raise FileNotFoundError(path)
        self.d.fs.opened.append(path)
        self._maybe_launch("File Explorer", ntpath.basename(path.rstrip("\\")) or path)


class _Input:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def type_text(self, text: str) -> None:
        self.d.typed.append((self.d.focus, text))
        win = self.d.windows.get(self.d.focus or -1)
        if win and win.uia and win.spec.text_target:
            node = next(n for n in win.uia.walk() if n.id == win.spec.text_target)
            node.value = (node.value or "") + text.replace("\r\n", "\n")
            win.dirty = True
            if not win.title.startswith("*"):
                win.title = "*" + win.title

    def press_chords(self, chords: Sequence[Chord]) -> None:
        self.d.chords.extend(str(c) for c in chords)

    def click(self, x: int, y: int, *, button: str = "left", count: int = 1) -> None:
        self.d.clicks.append((x, y, button, count))
        win = self.d.window_at(x, y)
        if win is None:
            return
        self.d.activate(win.handle)
        if button != "left" or win.uia is None:
            return
        hits = [
            n
            for n in win.uia.walk()
            if n.rect
            and n.on_invoke
            and Rect(
                win.rect.x + n.rect.x,
                win.rect.y + n.rect.y,
                n.rect.width,
                n.rect.height,
            ).contains(x, y)
        ]
        if hits:
            for _ in range(count):
                hits[-1].on_invoke(self.d, win, hits[-1])  # type: ignore[misc]


class _Uia:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def _element(self, win: FakeWindow, node: UiaNode) -> UIElement:
        rect = None
        if node.rect is not None:
            rect = Rect(
                win.rect.x + node.rect.x,
                win.rect.y + node.rect.y,
                node.rect.width,
                node.rect.height,
            )
        return UIElement(
            make_ref(win.handle, node.id),
            node.name,
            node.role,
            node.automation_id,
            node.class_name,
            node.value,
            rect,
            node.enabled,
            win.handle,
        )

    def _node(self, ref: str) -> Optional[tuple[FakeWindow, UiaNode]]:
        handle, path = parse_ref(ref)
        win = self.d.windows.get(handle)
        if win is None or win.uia is None:
            return None
        node = next((n for n in win.uia.walk() if n.id == path), None)
        return (win, node) if node else None

    def find(self, window: int, query: UiaQuery, limit: int) -> list[UIElement]:
        win = self.d.windows.get(window)
        if win is None:
            raise HandsError(ErrorCode.NO_WINDOW, "That window is gone.")
        if win.uia is None:
            return []
        out = []
        for node in win.uia.walk():
            el = self._element(win, node)
            if node is not win.uia and element_matches(el, query):
                out.append(el)
                if len(out) >= limit:
                    break
        return out

    def get(self, ref: str) -> Optional[UIElement]:
        found = self._node(ref)
        return self._element(*found) if found else None

    def invoke(self, ref: str) -> str:
        found = self._node(ref)
        if found is None:
            raise HandsError(ErrorCode.STALE, "That element is gone.")
        win, node = found
        self.d.invoked.append(ref)
        if node.role == "checkbox":
            node.value = "off" if node.value == "on" else "on"
            return "toggle"
        if node.on_invoke:
            node.on_invoke(self.d, win, node)
        return "invoke"

    def set_value(self, ref: str, value: str) -> None:
        found = self._node(ref)
        if found is None:
            raise HandsError(ErrorCode.STALE, "That element is gone.")
        win, node = found
        if node.role not in ("edit", "document", "combobox"):
            raise HandsError(ErrorCode.NOT_SUPPORTED, f"{node.name} doesn't take text.")
        node.value = value
        if win.spec.text_target == node.id:
            win.dirty = True


class _Clipboard:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def get_text(self) -> Optional[str]:
        return self.d.clipboard

    def set_text(self, text: Optional[str]) -> None:
        self.d.clipboard = text


class _Audio:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def _check(self) -> None:
        if not self.d.has_audio:
            raise HandsError(ErrorCode.NO_DEVICE, "There's no speaker or headphones.")

    def get(self) -> AudioState:
        self._check()
        return AudioState(self.d.volume, self.d.muted)

    def set_level(self, level: int) -> None:
        self._check()
        self.d.volume = max(0, min(100, int(level)))

    def set_muted(self, muted: bool) -> None:
        self._check()
        self.d.muted = bool(muted)


class _Display:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def _check(self) -> None:
        if not self.d.brightness_supported:
            raise not_supported(
                "This screen's brightness can't be changed by apps.",
                settings_uri="ms-settings:display",
            )

    def get_brightness(self) -> int:
        self._check()
        return self.d.brightness

    def set_brightness(self, level: int) -> None:
        self._check()
        self.d.brightness = max(0, min(100, int(level)))


class _Toggles:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def settings_uri(self, setting: str) -> str:
        return SETTINGS_URIS.get(setting, "ms-settings:")

    def get(self, setting: str) -> bool:
        if setting not in self.d.toggles:
            raise not_supported(
                f"{setting} can't be switched by apps.",
                settings_uri=self.settings_uri(setting),
            )
        return self.d.toggles[setting]

    def set(self, setting: str, on: bool) -> None:
        self.get(setting)
        self.d.toggles[setting] = bool(on)


class _Media:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def info(self) -> Optional[MediaInfo]:
        if not self.d.media:
            return None
        s = self.d.media[0]
        title, artist = s.playlist[s.index]
        return MediaInfo(title, artist, "", s.app, s.status)

    def command(self, command: str) -> None:
        if not self.d.media:
            return  # a media key with nothing listening does nothing
        s = self.d.media[0]
        if command == "play":
            s.status = "playing"
        elif command in ("pause", "stop"):
            s.status = "paused" if command == "pause" else "stopped"
        elif command == "toggle":
            s.status = "paused" if s.status == "playing" else "playing"
        elif command == "next":
            s.index = (s.index + 1) % len(s.playlist)
            s.status = "playing"
        elif command == "previous":
            s.index = (s.index - 1) % len(s.playlist)
            s.status = "playing"


class _Shell:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def run(
        self, command: str, *, cwd: Optional[str], timeout: float, limit: int
    ) -> ShellResult:
        res = self.d.run_shell(command, cwd, timeout)
        out, err = res.stdout[:limit], res.stderr[:limit]
        truncated = (
            res.truncated or len(out) < len(res.stdout) or len(err) < len(res.stderr)
        )
        return ShellResult(res.exit_code, out, err, res.timed_out, truncated)


class _Notifier:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def toast(self, title: str, body: str) -> None:
        self.d.notifications.append((title, body))


class _Power:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def lock(self) -> None:
        self.d.locked = True
        self.d.power_log.append("lock")

    def power(self, action: str) -> None:
        if action not in ("sleep", "signout", "restart", "shutdown"):
            raise HandsError(ErrorCode.BAD_ARGS, f"Unknown power action {action}.")
        self.d.power_log.append(action)


class _Info:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def info(self, what: str) -> dict[str, Any]:
        table: dict[str, dict[str, Any]] = {
            "battery": {"present": True, "percent": 80.0, "plugged": True},
            "cpu": {"percent": 12.0, "cores": 8},
            "memory": {"percent": 45.0, "used_gb": 7.2, "total_gb": 16.0},
            "disk": {
                "drive": "C:",
                "free_gb": 120.0,
                "total_gb": 512.0,
                "percent": 76.6,
            },
            "network": {
                "connected": self.d.toggles.get("wifi", False),
                "name": "HomeWiFi" if self.d.toggles.get("wifi") else "",
            },
            "uptime": {"seconds": 11_100},
            "os": {"name": "Windows 11", "version": "24H2"},
        }
        if what not in table:
            raise HandsError(ErrorCode.BAD_ARGS, f"Unknown info {what}.")
        return table[what]


def _png(width: int, height: int) -> bytes:
    """A tiny valid grey PNG whose IHDR carries the captured size (scaled 1/16)."""
    w, h = max(1, width // 16), max(1, height // 16)
    raw = b"".join(b"\x00" + b"\x80" * w for _ in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class _Capture:
    def __init__(self, d: FakeDesktop) -> None:
        self.d = d

    def capture(self, rect: Optional[Rect]) -> bytes:
        if rect is None:
            left = min(m.bounds.x for m in self.d.monitors)
            right = max(m.bounds.right for m in self.d.monitors)
            top = min(m.bounds.y for m in self.d.monitors)
            bottom = max(m.bounds.bottom for m in self.d.monitors)
            rect = Rect.from_ltrb(left, top, right, bottom)
        return _png(rect.width, rect.height)


def fake_backend(desktop: FakeDesktop) -> HandsBackend:
    """A ``HandsBackend`` over ``desktop`` (inline calls, no settling delay)."""
    return HandsBackend(
        name="fake",
        windows=_Windows(desktop),
        apps=_Apps(desktop),
        launcher=_Launcher(desktop),
        input=_Input(desktop),
        uia=_Uia(desktop),
        clipboard=_Clipboard(desktop),
        audio=_Audio(desktop),
        display=_Display(desktop),
        toggles=_Toggles(desktop),
        media=_Media(desktop),
        fs=desktop.fs,
        shell=_Shell(desktop),
        notifier=_Notifier(desktop),
        power=_Power(desktop),
        info=_Info(desktop),
        capture=_Capture(desktop),
        threaded=False,
        poll_interval_s=0.0,
        settle_s=0.0,
    )


__all__ = ["fake_backend"]

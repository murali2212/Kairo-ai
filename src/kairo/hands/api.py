"""OS-neutral driver protocols and value types for Kairo Hands.

Providers (``kairo.hands.providers``) hold all tool semantics: argument
parsing, name resolution, verification read-backs, undo tokens and user-facing
messages. Backends implement only primitive operations behind the protocols in
this module. ``kairo.hands.windows`` implements them with Win32/COM/WinRT and
``kairo.hands.fake`` implements them on an in-memory simulated desktop, so the
same provider code runs against both.

Backend methods are **synchronous**. Providers call them through
:meth:`HandsBackend.call`, which runs real backends in a worker thread
(``asyncio.to_thread``) and calls the simulator inline.

Backends report failures by raising :class:`HandsError` with one of the
:class:`ErrorCode` values, or the builtin ``OSError`` family for file-system
primitives (``FileNotFoundError``, ``FileExistsError``, ``PermissionError``...).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence, TypeVar

T = TypeVar("T")

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ErrorCode(str, Enum):
    """Machine-readable failure codes carried in ``ActionResult.error``."""

    BAD_ARGS = "bad_args"
    UNKNOWN_TOOL = "unknown_tool"
    NOT_FOUND = "not_found"
    APP_NOT_INSTALLED = "app_not_installed"
    AMBIGUOUS = "ambiguous"
    NO_WINDOW = "no_window"
    NOT_RUNNING = "not_running"
    NOT_SUPPORTED = "not_supported"
    EXISTS = "exists"
    PATH_REJECTED = "path_rejected"
    PERMISSION_DENIED = "permission_denied"
    TIMEOUT = "timeout"
    NO_DEVICE = "no_device"
    UNAVAILABLE = "unavailable"  # an optional dependency or OS service is missing
    STALE = "stale"  # undo or element reference no longer matches reality
    FAILED = "failed"
    INTERNAL = "internal"


class HandsError(Exception):
    """A failure with a short user-facing message.

    ``message`` is safe to show or speak. ``detail`` is for logs only.
    ``data`` carries structured extras (for example ambiguity candidates).
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        detail: str = "",
        data: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code
        self.message = message
        self.detail = detail
        self.data = dict(data or {})


def not_supported(message: str, *, settings_uri: str = "") -> HandsError:
    """A NOT_SUPPORTED error, optionally naming the ``ms-settings:`` page to open."""
    data = {"settings_uri": settings_uri} if settings_uri else None
    return HandsError(ErrorCode.NOT_SUPPORTED, message, data=data)


# ---------------------------------------------------------------------------
# Geometry and desktop values
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Rect:
    """An axis-aligned rectangle in virtual-desktop physical pixels."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.width // 2, self.y + self.height // 2

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px < self.right and self.y <= py < self.bottom

    def intersection(self, other: Rect) -> int:
        """Area of overlap with ``other`` (0 when disjoint)."""
        w = min(self.right, other.right) - max(self.x, other.x)
        h = min(self.bottom, other.bottom) - max(self.y, other.y)
        return w * h if w > 0 and h > 0 else 0

    def close_to(self, other: Rect, tolerance: int = 0) -> bool:
        return all(
            abs(a - b) <= tolerance
            for a, b in zip(self.as_list(), other.as_list(), strict=True)
        )

    def as_list(self) -> list[int]:
        return [self.x, self.y, self.width, self.height]

    @classmethod
    def from_seq(cls, values: Sequence[Any]) -> Rect:
        if len(values) != 4:
            raise ValueError("a rect needs exactly 4 numbers: x, y, width, height")
        x, y, w, h = (int(round(float(v))) for v in values)
        return cls(x, y, w, h)

    @classmethod
    def from_ltrb(cls, left: int, top: int, right: int, bottom: int) -> Rect:
        return cls(left, top, right - left, bottom - top)


@dataclass(frozen=True, slots=True)
class Monitor:
    """One display. ``number`` is the Windows display number (``\\\\.\\DISPLAYn``)."""

    index: int
    number: int
    name: str
    bounds: Rect
    work: Rect  # bounds minus taskbar and app bars
    internal: bool = False  # the laptop's own panel
    primary: bool = False
    scale: float = 1.0  # DPI scale factor (1.0 = 96 dpi)


class WindowState(str, Enum):
    NORMAL = "normal"
    MINIMIZED = "minimized"
    MAXIMIZED = "maximized"


@dataclass(slots=True)
class WindowInfo:
    """A top-level application window.

    ``rect`` is the visible frame (DWM extended frame bounds, without the
    invisible resize borders). For a minimized window it is the rect the
    window returns to when restored.
    """

    handle: int
    title: str
    app: str  # human app name ("Google Chrome")
    exe: str  # full executable path ("" when unknown)
    pid: int
    rect: Rect
    state: WindowState = WindowState.NORMAL
    focused: bool = False

    @property
    def exe_stem(self) -> str:
        return _stem(self.exe)

    def summary(self) -> dict[str, Any]:
        return {
            "handle": self.handle,
            "title": self.title,
            "app": self.app,
            "pid": self.pid,
            "rect": self.rect.as_list(),
            "state": self.state.value,
            "focused": self.focused,
        }


@dataclass(frozen=True, slots=True)
class AppEntry:
    """An installed, launchable app (Start-menu entry)."""

    name: str
    aumid: str = ""  # AppUserModelID for shell:AppsFolder launch
    exe: str = ""  # executable path or file name when known
    lnk: str = ""  # Start-menu shortcut path when known

    @property
    def exe_stem(self) -> str:
        return _stem(self.exe)


@dataclass(frozen=True, slots=True)
class ProcessInfo:
    pid: int
    name: str
    exe: str = ""


@dataclass(frozen=True, slots=True)
class UiaQuery:
    """What to look for in an app's UI Automation tree (see ``uia_query``)."""

    role: str = ""  # normalized control type, e.g. "button"
    name: str = ""  # case-insensitive substring of the element name
    automation_id: str = ""
    class_name: str = ""
    exact: bool = False  # name must match exactly (case-insensitive)


@dataclass(slots=True)
class UIElement:
    ref: str  # stable reference, accepted by uia.invoke / input.click
    name: str
    role: str
    automation_id: str = ""
    class_name: str = ""
    value: Optional[str] = None
    rect: Optional[Rect] = None
    enabled: bool = True
    window: int = 0

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ref": self.ref,
            "name": self.name,
            "role": self.role,
            "enabled": self.enabled,
        }
        if self.automation_id:
            out["automation_id"] = self.automation_id
        if self.value is not None:
            out["value"] = self.value
        if self.rect is not None:
            out["rect"] = self.rect.as_list()
        return out


@dataclass(frozen=True, slots=True)
class AudioState:
    level: int  # 0-100
    muted: bool


@dataclass(frozen=True, slots=True)
class MediaInfo:
    title: str
    artist: str = ""
    album: str = ""
    app: str = ""
    status: str = "unknown"  # playing | paused | stopped | unknown


@dataclass(frozen=True, slots=True)
class ShellResult:
    exit_code: Optional[int]
    stdout: str
    stderr: str
    timed_out: bool = False
    truncated: bool = False
    elapsed_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class FileStat:
    path: str
    is_dir: bool
    is_link: bool = False  # symlink or junction
    size: int = 0
    mtime: float = 0.0


@dataclass(frozen=True, slots=True)
class DirEntry:
    name: str
    path: str
    is_dir: bool
    is_link: bool = False


@dataclass(frozen=True, slots=True)
class TrashRecord:
    """Enough information for a backend to restore one recycled item."""

    original_path: str
    deleted_at: float
    is_dir: bool = False
    data: Mapping[str, Any] = field(default_factory=dict)  # backend-specific

    def to_dict(self) -> dict[str, Any]:
        return {
            "original_path": self.original_path,
            "deleted_at": self.deleted_at,
            "is_dir": self.is_dir,
            "data": dict(self.data),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> TrashRecord:
        return cls(
            original_path=str(d["original_path"]),
            deleted_at=float(d.get("deleted_at", 0.0)),
            is_dir=bool(d.get("is_dir", False)),
            data=dict(d.get("data") or {}),
        )


def _stem(path: str) -> str:
    base = path.replace("\\", "/").rsplit("/", 1)[-1]
    return base[:-4] if base.lower().endswith(".exe") else base.rsplit(".", 1)[0]


# ---------------------------------------------------------------------------
# Backend protocols (synchronous primitives)
# ---------------------------------------------------------------------------


class WindowManager(Protocol):
    def monitors(self) -> list[Monitor]: ...

    def list_windows(self) -> list[WindowInfo]:
        """Visible top-level app windows, front to back (z-order)."""

    def get_window(self, handle: int) -> Optional[WindowInfo]: ...

    def foreground(self) -> Optional[int]: ...

    def move(self, handle: int, rect: Rect) -> None:
        """Place the visible frame at ``rect`` (restores min/max first)."""

    def set_state(self, handle: int, state: WindowState) -> None: ...

    def get_placement(self, handle: int) -> dict[str, Any]:
        """Opaque, JSON-safe snapshot of state and restore rect, for undo."""

    def set_placement(self, handle: int, placement: Mapping[str, Any]) -> None: ...

    def focus(self, handle: int) -> bool: ...

    def close(self, handle: int) -> None:
        """Ask the window to close (WM_CLOSE). The app may refuse or prompt."""


class AppManager(Protocol):
    def installed_apps(self) -> list[AppEntry]:
        """Enumerate launchable apps. May be slow (the index caches it)."""

    def launch(self, app: AppEntry) -> None: ...

    def processes(self) -> list[ProcessInfo]: ...


class Launcher(Protocol):
    def open_uri(self, uri: str) -> None:
        """Open a URL or protocol URI (https:, ms-settings:, spotify:...)."""

    def open_path(self, path: str) -> None:
        """Open a file with its default app."""

    def open_folder(self, path: str) -> None:
        """Show a folder in Explorer."""


class InputDevice(Protocol):
    def type_text(self, text: str) -> None: ...

    def press_chords(self, chords: Sequence[Any]) -> None:
        """Press each :class:`kairo.hands.keys.Chord` in order."""

    def click(
        self, x: int, y: int, *, button: str = "left", count: int = 1
    ) -> None: ...


class UiaDriver(Protocol):
    def find(self, window: int, query: UiaQuery, limit: int) -> list[UIElement]: ...

    def get(self, ref: str) -> Optional[UIElement]: ...

    def invoke(self, ref: str) -> str:
        """Press/select/toggle/expand. Returns which pattern was used."""

    def set_value(self, ref: str, value: str) -> None: ...


class Clipboard(Protocol):
    def get_text(self) -> Optional[str]:
        """Clipboard text, or None when the clipboard holds no text."""

    def set_text(self, text: Optional[str]) -> None:
        """Replace the clipboard with ``text`` (None empties it)."""


class Audio(Protocol):
    def get(self) -> AudioState: ...

    def set_level(self, level: int) -> None: ...

    def set_muted(self, muted: bool) -> None: ...


class Display(Protocol):
    def get_brightness(self) -> int: ...

    def set_brightness(self, level: int) -> None: ...


class Toggles(Protocol):
    def get(self, setting: str) -> bool: ...

    def set(self, setting: str, on: bool) -> None: ...

    def settings_uri(self, setting: str) -> str: ...


class MediaControl(Protocol):
    def info(self) -> Optional[MediaInfo]: ...

    def command(self, command: str) -> None:
        """play | pause | toggle | next | previous | stop."""


class FileSystem(Protocol):
    flavor: str  # "windows" | "posix": path syntax rules

    def home(self) -> str: ...

    def known_folders(self) -> dict[str, str]:
        """Lower-case folder name -> absolute path (downloads, documents, ...)."""

    def stat(self, path: str) -> Optional[FileStat]:
        """``lstat``-style: links are reported, not followed. None if missing."""

    def scandir(self, path: str) -> list[DirEntry]: ...

    def realpath(self, path: str) -> str: ...

    def read_bytes(self, path: str, limit: int = -1) -> bytes: ...

    def write_bytes(self, path: str, data: bytes) -> None: ...

    def mkdirs(self, path: str) -> None: ...

    def rename(self, src: str, dst: str) -> None:
        """Move without overwriting; raises FileExistsError if ``dst`` exists."""

    def copy_file(self, src: str, dst: str) -> None: ...

    def remove_file(self, path: str) -> None: ...

    def trash(self, path: str) -> TrashRecord: ...

    def restore(self, record: TrashRecord) -> None: ...

    def index_search(
        self, query: str, folder: str, *, content: bool, limit: int
    ) -> Optional[list[str]]:
        """Search the OS index. None means no index is available."""


class Shell(Protocol):
    def run(
        self, command: str, *, cwd: Optional[str], timeout: float, limit: int
    ) -> ShellResult: ...


class Notifier(Protocol):
    def toast(self, title: str, body: str) -> None: ...


class Power(Protocol):
    def lock(self) -> None: ...

    def power(self, action: str) -> None:
        """sleep | signout | restart | shutdown."""


class SystemInfo(Protocol):
    def info(self, what: str) -> dict[str, Any]: ...


class ScreenCapture(Protocol):
    def capture(self, rect: Optional[Rect]) -> bytes:
        """PNG bytes of ``rect`` (None = the whole virtual desktop)."""


@dataclass(slots=True)
class HandsBackend:
    """Everything a provider may touch, as one bundle."""

    name: str
    windows: WindowManager
    apps: AppManager
    launcher: Launcher
    input: InputDevice
    uia: UiaDriver
    clipboard: Clipboard
    audio: Audio
    display: Display
    toggles: Toggles
    media: MediaControl
    fs: FileSystem
    shell: Shell
    notifier: Notifier
    power: Power
    info: SystemInfo
    capture: ScreenCapture
    threaded: bool = True  # run calls in a worker thread
    poll_interval_s: float = 0.15  # read-back polling period
    settle_s: float = 3.0  # how long to wait for windows/processes to appear

    async def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Run a blocking backend primitive without blocking the event loop."""
        if self.threaded:
            return await asyncio.to_thread(fn, *args, **kwargs)
        return fn(*args, **kwargs)


__all__ = [
    "AppEntry",
    "AppManager",
    "Audio",
    "AudioState",
    "Clipboard",
    "DirEntry",
    "Display",
    "ErrorCode",
    "FileStat",
    "FileSystem",
    "HandsBackend",
    "HandsError",
    "InputDevice",
    "Launcher",
    "MediaControl",
    "MediaInfo",
    "Monitor",
    "Notifier",
    "Power",
    "ProcessInfo",
    "Rect",
    "ScreenCapture",
    "Shell",
    "ShellResult",
    "SystemInfo",
    "Toggles",
    "TrashRecord",
    "UIElement",
    "UiaDriver",
    "UiaQuery",
    "WindowInfo",
    "WindowManager",
    "WindowState",
    "not_supported",
]

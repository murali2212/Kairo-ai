"""Screen capture protocol, result type, and a deterministic fake.

The Windows implementation lives in :mod:`kairo.eyes.capture_windows` and is
imported lazily so this module stays import-cheap on every platform.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, Union, runtime_checkable

from kairo.eyes.geometry import Monitor, Point, Rect, VirtualDesktop
from kairo.eyes.png import encode_rgb, png_size

__all__ = [
    "Capture",
    "CaptureError",
    "FakeCapture",
    "FakeElement",
    "FakeScene",
    "MonitorRef",
    "ScreenCapturer",
    "WindowRef",
]

WindowRef = Union[int, str, None]
"""A window handle (``int``), a title substring (``str``), or ``None`` for the
foreground window."""

MonitorRef = Union[int, Literal["all"], None]
"""A 0-based monitor index, ``"all"`` for the whole virtual desktop, or
``None`` for the monitor under the foreground window (primary as fallback)."""

MAX_CAPTURE_PIXELS = 7680 * 4320  # refuse absurd regions (8K worth of pixels)


class CaptureError(RuntimeError):
    """Raised when a capture cannot be taken."""


@dataclass(frozen=True, slots=True)
class Capture:
    """One captured image plus where it came from on the virtual desktop."""

    png: bytes
    rect: Rect  # virtual-desktop pixels covered by the image
    target: Literal["screen", "window", "region"]
    monitor: int | None = None  # index into VirtualDesktop.monitors
    scale: float = 1.0
    window_title: str = ""
    backend: str = ""

    @property
    def size(self) -> tuple[int, int]:
        return png_size(self.png)

    @property
    def origin(self) -> Point:
        return Point(self.rect.x, self.rect.y)

    def to_output(self) -> dict[str, Any]:
        """Tool-result form: PNG bytes plus geometry (JSON-safe except ``png``)."""
        width, height = self.size
        return {
            "png": self.png,
            "mime": "image/png",
            "width": width,
            "height": height,
            "rect": self.rect.to_dict(),
            "target": self.target,
            "monitor": self.monitor,
            "scale": self.scale,
            "window_title": self.window_title,
        }


@runtime_checkable
class ScreenCapturer(Protocol):
    """Takes PNG screenshots in virtual-desktop coordinates."""

    name: str

    def desktop(self) -> VirtualDesktop:
        """Current monitor layout."""

    async def capture_screen(self, monitor: MonitorRef = None) -> Capture: ...

    async def capture_window(self, window: WindowRef = None) -> Capture: ...

    async def capture_region(self, rect: Rect) -> Capture: ...


def check_region(rect: Rect, desktop: VirtualDesktop) -> Rect:
    """Clip ``rect`` to the virtual desktop and reject empty or huge regions."""
    clipped = rect.intersection(desktop.bounds)
    if clipped is None or clipped.w < 1 or clipped.h < 1:
        raise CaptureError("region is outside the virtual desktop")
    if clipped.w * clipped.h > MAX_CAPTURE_PIXELS:
        raise CaptureError("region is too large to capture")
    return Rect(
        float(int(clipped.x)),
        float(int(clipped.y)),
        float(max(1, int(round(clipped.w)))),
        float(max(1, int(round(clipped.h)))),
    )


def resolve_monitor(
    desktop: VirtualDesktop, monitor: MonitorRef, foreground: Rect | None
) -> tuple[int | None, Rect]:
    """Map a :data:`MonitorRef` to ``(index, rect)``."""
    if monitor == "all":
        return None, desktop.bounds
    if monitor is None:
        if foreground is not None:
            chosen = desktop.monitor_for(foreground)
        else:
            chosen = desktop.primary
        return desktop.monitors.index(chosen), chosen.rect
    if isinstance(monitor, bool) or not isinstance(monitor, int):
        raise CaptureError("monitor must be an index, 'all' or None")
    if not 0 <= monitor < len(desktop.monitors):
        raise CaptureError(
            f"monitor {monitor} does not exist ({len(desktop.monitors)} connected)"
        )
    return monitor, desktop.monitors[monitor].rect


# ---------------------------------------------------------------------------
# Fake
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FakeElement:
    """A coloured rectangle with text on the fake screen (a button, a label)."""

    rect: Rect
    text: str = ""
    color: tuple[int, int, int] = (230, 230, 235)


@dataclass(slots=True)
class FakeScene:
    """What the fake screen shows. Shared by :class:`FakeCapture` and the fake OCR."""

    desktop: VirtualDesktop = field(
        default_factory=lambda: VirtualDesktop(
            (
                Monitor(Rect(0, 0, 1920, 1080), 1.0, True, "1"),
                Monitor(Rect(1920, -180, 2560, 1440), 1.5, False, "2"),
            )
        )
    )
    elements: list[FakeElement] = field(default_factory=list)
    windows: dict[str, Rect] = field(default_factory=dict)  # title -> rect
    foreground: str = ""  # title of the foreground window

    @classmethod
    def demo(cls) -> "FakeScene":
        """A small, realistic scene: a Settings window with a few controls."""
        return cls(
            elements=[
                FakeElement(Rect(200, 120, 900, 60), "Settings", (32, 34, 40)),
                FakeElement(Rect(240, 220, 220, 44), "Night light", (60, 64, 76)),
                FakeElement(Rect(240, 290, 220, 44), "Display resolution"),
                FakeElement(Rect(980, 220, 90, 44), "Off", (124, 92, 255)),
                FakeElement(Rect(2100, 200, 400, 50), "Downloads folder"),
            ],
            windows={
                "Settings": Rect(200, 120, 900, 640),
                "Explorer": Rect(2050, 150, 1200, 800),
            },
            foreground="Settings",
        )


def _background(index: int | None) -> tuple[int, int, int]:
    palette = [(18, 22, 34), (24, 30, 44), (30, 26, 40), (20, 34, 30)]
    return palette[(index or 0) % len(palette)]


class FakeCapture:
    """Deterministic in-memory screenshots of a :class:`FakeScene`.

    Each monitor gets a solid background; elements are drawn as filled
    rectangles. The same scene and region always produce identical PNG bytes.
    """

    name = "fake"

    def __init__(self, scene: FakeScene | None = None) -> None:
        self.scene = scene if scene is not None else FakeScene.demo()
        self.calls: list[tuple[str, Any]] = []

    def desktop(self) -> VirtualDesktop:
        return self.scene.desktop

    async def capture_screen(self, monitor: MonitorRef = None) -> Capture:
        self.calls.append(("screen", monitor))
        fg = self.scene.windows.get(self.scene.foreground)
        index, rect = resolve_monitor(self.scene.desktop, monitor, fg)
        mon = self.scene.desktop.monitors[index] if index is not None else None
        return self._render(
            rect, "screen", index, mon.scale if mon else 1.0, window_title=""
        )

    async def capture_window(self, window: WindowRef = None) -> Capture:
        self.calls.append(("window", window))
        title = self._find_window(window)
        rect = check_region(self.scene.windows[title], self.scene.desktop)
        mon = self.scene.desktop.monitor_for(rect)
        return self._render(
            rect,
            "window",
            self.scene.desktop.monitors.index(mon),
            mon.scale,
            window_title=title,
        )

    async def capture_region(self, rect: Rect) -> Capture:
        self.calls.append(("region", rect))
        clipped = check_region(rect, self.scene.desktop)
        mon = self.scene.desktop.monitor_for(clipped)
        return self._render(
            clipped, "region", self.scene.desktop.monitors.index(mon), mon.scale
        )

    def _find_window(self, window: WindowRef) -> str:
        if window is None:
            if not self.scene.foreground:
                raise CaptureError("there is no foreground window")
            return self.scene.foreground
        if isinstance(window, int):
            titles = list(self.scene.windows)
            if 0 <= window < len(titles):
                return titles[window]
            raise CaptureError(f"no window with handle {window}")
        needle = window.casefold()
        for title in self.scene.windows:
            if needle in title.casefold():
                return title
        raise CaptureError(f"no window matching {window!r}")

    def _render(
        self,
        rect: Rect,
        target: Literal["screen", "window", "region"],
        monitor: int | None,
        scale: float,
        window_title: str = "",
    ) -> Capture:
        rect = check_region(rect, self.scene.desktop)
        width, height = int(rect.w), int(rect.h)
        x0, y0 = int(rect.x), int(rect.y)
        rows = [bytearray(bytes(_background(None)) * width) for _ in range(height)]
        for idx, mon in enumerate(self.scene.desktop.monitors):
            self._fill(rows, x0, y0, width, height, mon.rect, _background(idx))
        for el in self.scene.elements:
            self._fill(rows, x0, y0, width, height, el.rect, el.color)
        png = encode_rgb(width, height, b"".join(rows))
        return Capture(png, rect, target, monitor, scale, window_title, self.name)

    @staticmethod
    def _fill(
        rows: list[bytearray],
        x0: int,
        y0: int,
        width: int,
        height: int,
        area: Rect,
        color: tuple[int, int, int],
    ) -> None:
        left = max(int(area.x) - x0, 0)
        right = min(int(area.x2) - x0, width)
        top = max(int(area.y) - y0, 0)
        bottom = min(int(area.y2) - y0, height)
        if right <= left or bottom <= top:
            return
        span = bytes(color) * (right - left)
        for row in rows[top:bottom]:
            row[left * 3 : right * 3] = span

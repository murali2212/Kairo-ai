"""Windows screen capture: ``mss`` (GDI BitBlt) with optional ``dxcam`` (DXGI).

Everything Windows-specific is imported lazily, so this module imports on any
platform; constructing :class:`WindowsCapture` off Windows raises
:class:`~kairo.eyes.capture.CaptureError`.

Coordinates: the process is switched to per-monitor DPI awareness (v2) on
first use, so window rectangles and monitor bounds are physical pixels in the
virtual-desktop space, the same space ``mss`` grabs from.

Unverified here (no Windows desktop in CI containers): the Win32 calls and the
``dxcam`` output matching. They follow the documented APIs and are exercised
by ``tests/eyes/test_capture_windows_live.py`` on ``windows-latest``.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any, Literal

from kairo.eyes.capture import (
    Capture,
    CaptureError,
    MonitorRef,
    WindowRef,
    check_region,
    resolve_monitor,
)
from kairo.eyes.geometry import Monitor, Rect, VirtualDesktop

__all__ = ["WindowsCapture"]

_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DPI_AWARENESS_PER_MONITOR_V2 = -4
_dpi_ready = False


def _ensure_dpi_awareness() -> None:
    """Opt the process into per-monitor DPI awareness (idempotent, best effort)."""
    global _dpi_ready
    if _dpi_ready:
        return
    import ctypes

    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(_DPI_AWARENESS_PER_MONITOR_V2)
        )
    except (AttributeError, OSError):  # Windows < 10 1703
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            user32.SetProcessDPIAware()
    _dpi_ready = True


def _monitor_scale(rect: Rect) -> float:
    """DPI scale of the monitor at ``rect``'s centre via ``GetDpiForMonitor``."""
    import ctypes
    from ctypes import wintypes

    point = wintypes.POINT(int(rect.center.x), int(rect.center.y))
    hmon = ctypes.windll.user32.MonitorFromPoint(point, 2)  # MONITOR_DEFAULTTONEAREST
    dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
    try:
        ctypes.windll.shcore.GetDpiForMonitor(
            hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
        )
    except (AttributeError, OSError):
        return 1.0
    return dpi_x.value / 96.0 if dpi_x.value else 1.0


def _window_title(hwnd: int) -> str:
    import ctypes

    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _window_rect(hwnd: int) -> Rect:
    """Visible frame bounds (without the drop shadow) of a top-level window."""
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        _DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if hr != 0 and not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise CaptureError(f"cannot read the bounds of window {hwnd}")
    return Rect.from_corners(rect.left, rect.top, rect.right, rect.bottom)


def _find_window(window: WindowRef) -> int:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    if window is None:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            raise CaptureError("there is no foreground window")
        return int(hwnd)
    if isinstance(window, int):
        if not user32.IsWindow(window):
            raise CaptureError(f"no window with handle {window}")
        return window
    needle = window.casefold()
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _visit(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd) and needle in _window_title(hwnd).casefold():
            found.append(int(hwnd))
            return False
        return True

    user32.EnumWindows(_visit, 0)
    if not found:
        raise CaptureError(f"no visible window matching {window!r}")
    return found[0]


class WindowsCapture:
    """Real screen capture on Windows.

    ``backend="auto"`` uses ``dxcam`` for single-monitor grabs when it is
    installed and falls back to ``mss`` (always required) otherwise.
    """

    def __init__(self, *, backend: Literal["auto", "mss", "dxcam"] = "auto") -> None:
        if sys.platform != "win32":
            raise CaptureError("WindowsCapture needs Windows")
        try:
            import mss  # noqa: F401
        except ImportError as exc:  # pragma: no cover - depends on install
            raise CaptureError(
                "screen capture needs the 'mss' package (pip install mss)"
            ) from exc
        self.backend = backend
        self.name = "windows"
        self._dxcam_cameras: dict[int, Any] = {}

    # -- layout --------------------------------------------------------------

    def desktop(self) -> VirtualDesktop:
        import mss

        _ensure_dpi_awareness()
        with mss.mss() as sct:
            raw = list(sct.monitors[1:])  # [0] is the union of all monitors
        monitors = []
        for i, m in enumerate(raw):
            rect = Rect(m["left"], m["top"], m["width"], m["height"])
            primary = m["left"] == 0 and m["top"] == 0
            monitors.append(Monitor(rect, _monitor_scale(rect), primary, str(i + 1)))
        if not monitors:
            raise CaptureError("no monitors found")
        return VirtualDesktop(tuple(monitors))

    # -- captures ------------------------------------------------------------

    async def capture_screen(self, monitor: MonitorRef = None) -> Capture:
        return await asyncio.to_thread(self._capture_screen_sync, monitor)

    async def capture_window(self, window: WindowRef = None) -> Capture:
        return await asyncio.to_thread(self._capture_window_sync, window)

    async def capture_region(self, rect: Rect) -> Capture:
        return await asyncio.to_thread(self._capture_region_sync, rect)

    def _capture_screen_sync(self, monitor: MonitorRef) -> Capture:
        desktop = self.desktop()
        foreground = None
        if monitor is None:
            try:
                foreground = _window_rect(_find_window(None))
            except CaptureError:
                foreground = None
        index, rect = resolve_monitor(desktop, monitor, foreground)
        scale = desktop.monitors[index].scale if index is not None else 1.0
        png, backend = self._grab(rect, desktop, index)
        return Capture(png, rect, "screen", index, scale, "", backend)

    def _capture_window_sync(self, window: WindowRef) -> Capture:
        desktop = self.desktop()
        hwnd = _find_window(window)
        rect = check_region(_window_rect(hwnd), desktop)
        mon = desktop.monitor_for(rect)
        png, backend = self._grab(rect, desktop, None)
        return Capture(
            png,
            rect,
            "window",
            desktop.monitors.index(mon),
            mon.scale,
            _window_title(hwnd),
            backend,
        )

    def _capture_region_sync(self, rect: Rect) -> Capture:
        desktop = self.desktop()
        clipped = check_region(rect, desktop)
        mon = desktop.monitor_for(clipped)
        png, backend = self._grab(clipped, desktop, None)
        return Capture(
            png, clipped, "region", desktop.monitors.index(mon), mon.scale, "", backend
        )

    # -- backends ------------------------------------------------------------

    def _grab(
        self, rect: Rect, desktop: VirtualDesktop, monitor: int | None
    ) -> tuple[bytes, str]:
        if self.backend in ("auto", "dxcam"):
            png = self._grab_dxcam(rect, desktop)
            if png is not None:
                return png, "dxcam"
            if self.backend == "dxcam":
                raise CaptureError("dxcam is not available for this region")
        return self._grab_mss(rect), "mss"

    @staticmethod
    def _grab_mss(rect: Rect) -> bytes:
        import mss
        import mss.tools

        box = {
            "left": int(rect.x),
            "top": int(rect.y),
            "width": int(rect.w),
            "height": int(rect.h),
        }
        with mss.mss() as sct:
            shot = sct.grab(box)
            return mss.tools.to_png(shot.rgb, shot.size)

    def _grab_dxcam(self, rect: Rect, desktop: VirtualDesktop) -> bytes | None:
        """DXGI grab when ``rect`` lies on one monitor; ``None`` to fall back."""
        try:
            import dxcam
        except ImportError:
            return None
        mon = desktop.monitor_for(rect)
        if not mon.rect.contains_rect(rect):
            return None
        index = desktop.monitors.index(mon)
        try:
            camera = self._dxcam_cameras.get(index)
            if camera is None:
                camera = dxcam.create(output_idx=index, output_color="RGB")
                self._dxcam_cameras[index] = camera
            # DXGI output order is not guaranteed to match GDI monitor order:
            # only trust the camera when its output has this monitor's size.
            if (camera.width, camera.height) != (int(mon.rect.w), int(mon.rect.h)):
                return None
            region = (
                int(rect.x - mon.rect.x),
                int(rect.y - mon.rect.y),
                int(rect.x2 - mon.rect.x),
                int(rect.y2 - mon.rect.y),
            )
            frame = camera.grab(region=region)
        except Exception:  # noqa: BLE001 - any DXGI failure falls back to mss
            return None
        if frame is None:  # no new frame since the last grab
            return None
        import mss.tools

        height, width = int(frame.shape[0]), int(frame.shape[1])
        return mss.tools.to_png(frame.tobytes(), (width, height))

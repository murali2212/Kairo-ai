"""Win32 window manager: monitors, windows, placement and focus (ctypes).

All coordinates are physical pixels: the process opts into per-monitor DPI
awareness (v2) before anything else, so ``SetWindowPos``, monitor work areas,
``SendInput`` and screenshots agree. Rects exchanged with providers are the
*visible* frame (``DWMWA_EXTENDED_FRAME_BOUNDS``), corrected back to window
rects for ``SetWindowPos``.

This module imports on any OS; Win32 is only touched when a method runs.
Ideas for laptop-panel detection (``QueryDisplayConfig`` output technology),
UWP frame-host process resolution, the cloaked-window filter and the
foreground-lock workaround come from atticus-windows (MIT, (c) 2026
SaarthurR), rewritten here.
"""

from __future__ import annotations

import ctypes
import os
import re
from ctypes import wintypes as W
from typing import Any, Callable, Mapping, Optional

from kairo.hands.api import (
    ErrorCode,
    HandsError,
    Monitor,
    Rect,
    WindowInfo,
    WindowState,
)
from kairo.hands.geometry import frame_to_window_rect

SW_SHOWNORMAL, SW_SHOWMINIMIZED, SW_MAXIMIZE = 1, 2, 3
SW_MINIMIZE, SW_RESTORE = 6, 9
SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
WM_CLOSE = 0x0010
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x80, 0x40000
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
WPF_RESTORETOMAXIMIZED = 0x2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INTERNAL_TECH = {6, 11, 13, 0x80000000}  # LVDS, eDP, UDI embedded, internal
SHELL_PROCESSES = frozenset(
    {
        "textinputhost.exe",
        "searchhost.exe",
        "startmenuexperiencehost.exe",
        "shellexperiencehost.exe",
        "lockapp.exe",
        "searchapp.exe",
    }
)


class POINT(ctypes.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", W.DWORD),
        ("rcMonitor", W.RECT),
        ("rcWork", W.RECT),
        ("dwFlags", W.DWORD),
        ("szDevice", W.WCHAR * 32),
    ]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", W.UINT),
        ("flags", W.UINT),
        ("showCmd", W.UINT),
        ("ptMinPosition", POINT),
        ("ptMaxPosition", POINT),
        ("rcNormalPosition", W.RECT),
    ]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", W.DWORD), ("HighPart", W.LONG)]


class PATH_INFO(ctypes.Structure):  # DISPLAYCONFIG_PATH_INFO, flattened (72 bytes)
    _fields_ = [
        ("srcAdapter", LUID),
        ("srcId", ctypes.c_uint32),
        ("srcMode", ctypes.c_uint32),
        ("srcFlags", ctypes.c_uint32),
        ("tgtAdapter", LUID),
        ("tgtId", ctypes.c_uint32),
        ("tgtMode", ctypes.c_uint32),
        ("tech", ctypes.c_uint32),
        ("rotation", ctypes.c_uint32),
        ("scaling", ctypes.c_uint32),
        ("rate", ctypes.c_uint32 * 2),
        ("scanline", ctypes.c_uint32),
        ("available", W.BOOL),
        ("tgtFlags", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
    ]


class DC_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("size", ctypes.c_uint32),
        ("adapter", LUID),
        ("id", ctypes.c_uint32),
    ]


class SOURCE_NAME(ctypes.Structure):
    _fields_ = [("header", DC_HEADER), ("gdi", W.WCHAR * 32)]


def rect_of(r: W.RECT) -> Rect:
    return Rect.from_ltrb(r.left, r.top, r.right, r.bottom)


def display_number(device: str) -> Optional[int]:
    """``\\\\.\\DISPLAY2`` -> 2."""
    m = re.search(r"DISPLAY(\d+)$", device or "")
    return int(m.group(1)) if m else None


class Win32:
    """Lazily bound DLLs with 64-bit-safe prototypes."""

    def __init__(self) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        self.dwmapi = ctypes.WinDLL("dwmapi")  # type: ignore[attr-defined]
        self.version = ctypes.WinDLL("version")  # type: ignore[attr-defined]
        u = self.user32
        u.GetForegroundWindow.restype = W.HWND
        u.GetWindow.restype = W.HWND
        u.GetWindow.argtypes = [W.HWND, W.UINT]
        u.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
        u.GetWindowThreadProcessId.restype = W.DWORD
        u.SetWindowPos.argtypes = [W.HWND, W.HWND] + [ctypes.c_int] * 4 + [W.UINT]
        u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
        u.GetWindowTextLengthW.argtypes = [W.HWND]
        u.IsWindow.argtypes = [W.HWND]
        u.IsWindowVisible.argtypes = [W.HWND]
        u.IsIconic.argtypes = [W.HWND]
        u.IsZoomed.argtypes = [W.HWND]
        u.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
        u.GetWindowRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
        u.GetWindowLongW.argtypes = [W.HWND, ctypes.c_int]
        u.GetWindowPlacement.argtypes = [W.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        u.SetWindowPlacement.argtypes = [W.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        u.SetForegroundWindow.argtypes = [W.HWND]
        u.BringWindowToTop.argtypes = [W.HWND]
        u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        u.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
        u.MonitorFromWindow.restype = W.HMONITOR
        u.GetMonitorInfoW.argtypes = [W.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
        u.EnumChildWindows.argtypes = [W.HWND, ctypes.c_void_p, W.LPARAM]
        u.AttachThreadInput.argtypes = [W.DWORD, W.DWORD, W.BOOL]
        self.dwmapi.DwmGetWindowAttribute.argtypes = [
            W.HWND,
            W.DWORD,
            ctypes.c_void_p,
            W.DWORD,
        ]
        k = self.kernel32
        k.OpenProcess.restype = W.HANDLE
        k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [
            W.HANDLE,
            W.DWORD,
            W.LPWSTR,
            ctypes.POINTER(W.DWORD),
        ]
        k.CloseHandle.argtypes = [W.HANDLE]

    def enable_dpi_awareness(self) -> None:
        """Per-monitor DPI awareness v2 (Windows 10 1703+), with fallbacks."""
        try:
            if self.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
        except (AttributeError, OSError):
            pass
        try:
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            self.user32.SetProcessDPIAware()


class Win32WindowManager:
    """``WindowManager`` over user32/dwmapi."""

    def __init__(self, api: Optional[Win32] = None) -> None:
        self.api = api or Win32()
        self.api.enable_dpi_awareness()
        self._names: dict[str, str] = {}
        self._own_pid = os.getpid()

    # -- monitors ----------------------------------------------------------

    def _panels(self) -> dict[str, bool]:
        """GDI device name -> is the laptop's built-in panel."""
        u = self.api.user32
        out: dict[str, bool] = {}
        n_path, n_mode = ctypes.c_uint32(), ctypes.c_uint32()
        try:
            if u.GetDisplayConfigBufferSizes(
                2, ctypes.byref(n_path), ctypes.byref(n_mode)
            ):
                return out
            paths = (PATH_INFO * max(1, n_path.value))()
            modes = (ctypes.c_byte * (64 * max(1, n_mode.value)))()
            if u.QueryDisplayConfig(
                2, ctypes.byref(n_path), paths, ctypes.byref(n_mode), modes, None
            ):
                return out
            for p in paths[: n_path.value]:
                src = SOURCE_NAME(
                    DC_HEADER(1, ctypes.sizeof(SOURCE_NAME), p.srcAdapter, p.srcId)
                )
                if u.DisplayConfigGetDeviceInfo(ctypes.byref(src)) == 0:
                    out[src.gdi] = p.tech in INTERNAL_TECH
        except (AttributeError, OSError):
            pass
        return out

    def _has_battery(self) -> bool:
        class SPS(ctypes.Structure):
            _fields_ = [
                ("ac", ctypes.c_ubyte),
                ("flag", ctypes.c_ubyte),
                ("pct", ctypes.c_ubyte),
                ("saver", ctypes.c_ubyte),
                ("life", W.DWORD),
                ("full", W.DWORD),
            ]

        s = SPS()
        if not self.api.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return False
        return s.flag != 255 and not (s.flag & 128)  # 128 = no system battery

    def monitors(self) -> list[Monitor]:
        u = self.api.user32
        found: list[tuple[MONITORINFOEXW, float]] = []
        proc_type = ctypes.WINFUNCTYPE(  # type: ignore[attr-defined]
            W.BOOL, W.HMONITOR, W.HDC, ctypes.POINTER(W.RECT), W.LPARAM
        )

        def each(hmon: Any, _dc: Any, _r: Any, _l: Any) -> bool:
            mi = MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
            if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                found.append((mi, self._scale(hmon)))
            return True

        u.EnumDisplayMonitors(None, None, proc_type(each), 0)
        panels = self._panels()
        out = []
        for i, (mi, scale) in enumerate(found):
            out.append(
                Monitor(
                    index=i,
                    number=display_number(mi.szDevice) or i + 1,
                    name=mi.szDevice,
                    bounds=rect_of(mi.rcMonitor),
                    work=rect_of(mi.rcWork),
                    internal=panels.get(mi.szDevice, False),
                    primary=bool(mi.dwFlags & 1),
                    scale=scale,
                )
            )
        if out and not any(m.internal for m in out) and self._has_battery():
            # No EDID answer: on a laptop the built-in panel is usually primary.
            out = [
                Monitor(
                    m.index,
                    m.number,
                    m.name,
                    m.bounds,
                    m.work,
                    m.primary,
                    m.primary,
                    m.scale,
                )
                for m in out
            ]
        return out

    def _scale(self, hmon: Any) -> float:
        try:
            x, y = W.UINT(), W.UINT()
            shcore = ctypes.WinDLL("shcore")  # type: ignore[attr-defined]
            if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
                return x.value / 96.0
        except (AttributeError, OSError):
            pass
        return 1.0

    # -- processes ---------------------------------------------------------

    def _pid(self, hwnd: int) -> int:
        pid = W.DWORD()
        self.api.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def exe_of(self, pid: int) -> str:
        k = self.api.kernel32
        h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf, n = ctypes.create_unicode_buffer(1024), W.DWORD(1024)
            ok = k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
            return buf.value if ok else ""
        finally:
            k.CloseHandle(h)

    def _real_pid(self, hwnd: int) -> int:
        """UWP apps draw inside ApplicationFrameHost; the app is a child's process."""
        pid = self._pid(hwnd)
        if not self.exe_of(pid).lower().endswith("applicationframehost.exe"):
            return pid
        hits: list[int] = []
        proc_type = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)  # type: ignore[attr-defined]

        def each(child: Any, _l: Any) -> bool:
            cpid = self._pid(child)
            if cpid != pid:
                hits.append(cpid)
                return False
            return True

        self.api.user32.EnumChildWindows(hwnd, proc_type(each), 0)
        return hits[0] if hits else pid

    def app_name(self, exe: str) -> str:
        """The app's own name from its version info ("Google Chrome")."""
        if exe in self._names:
            return self._names[exe]
        name = os.path.splitext(os.path.basename(exe))[0]
        v = self.api.version
        try:
            size = v.GetFileVersionInfoSizeW(exe, None)
            if size:
                data = ctypes.create_string_buffer(size)
                v.GetFileVersionInfoW(exe, 0, size, data)
                ptr, ln = ctypes.c_void_p(), W.UINT()
                if (
                    v.VerQueryValueW(
                        data,
                        "\\VarFileInfo\\Translation",
                        ctypes.byref(ptr),
                        ctypes.byref(ln),
                    )
                    and ln.value >= 4
                ):
                    lang, cp = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint16))[0:2]
                    key = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription"
                    if v.VerQueryValueW(data, key, ctypes.byref(ptr), ctypes.byref(ln)):
                        desc = ctypes.wstring_at(ptr, max(0, ln.value - 1)).strip()
                        if 0 < len(desc) < 48 and not re.search(
                            r"\b(host|launcher|helper|runtime|setup)\b", desc, re.I
                        ):
                            name = desc
        except OSError:
            pass
        self._names[exe] = name
        return name

    # -- windows ----------------------------------------------------------

    def _title(self, hwnd: int) -> str:
        u = self.api.user32
        n = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(max(1, n + 1))
        u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _cloaked(self, hwnd: int) -> bool:
        v = ctypes.c_int()
        self.api.dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v)
        )
        return bool(v.value)

    def _window_rect(self, hwnd: int) -> Rect:
        r = W.RECT()
        self.api.user32.GetWindowRect(hwnd, ctypes.byref(r))
        return rect_of(r)

    def _frame(self, hwnd: int) -> Rect:
        r = W.RECT()
        if self.api.dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)
        ):
            return self._window_rect(hwnd)
        return rect_of(r)

    def _placement(self, hwnd: int) -> WINDOWPLACEMENT:
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if not self.api.user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            raise HandsError(ErrorCode.NO_WINDOW, "That window is gone.")
        return wp

    def _restore_rect(self, hwnd: int) -> Rect:
        """rcNormalPosition is in workspace coordinates: shift by the work-area
        offset of the window's monitor to get screen coordinates."""
        wp = self._placement(hwnd)
        u = self.api.user32
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
        dx = mi.rcWork.left - mi.rcMonitor.left
        dy = mi.rcWork.top - mi.rcMonitor.top
        r = rect_of(wp.rcNormalPosition)
        return Rect(r.x + dx, r.y + dy, r.width, r.height)

    def _state(self, hwnd: int) -> WindowState:
        u = self.api.user32
        if u.IsIconic(hwnd):
            return WindowState.MINIMIZED
        if u.IsZoomed(hwnd):
            return WindowState.MAXIMIZED
        return WindowState.NORMAL

    def _info(self, hwnd: int, fg: Optional[int]) -> Optional[WindowInfo]:
        title = self._title(hwnd)
        pid = self._real_pid(hwnd)
        exe = self.exe_of(pid)
        if not title or not exe or os.path.basename(exe).lower() in SHELL_PROCESSES:
            return None
        state = self._state(hwnd)
        rect = (
            self._restore_rect(hwnd)
            if state is WindowState.MINIMIZED
            else (self._frame(hwnd))
        )
        return WindowInfo(
            hwnd, title, self.app_name(exe), exe, pid, rect, state, focused=hwnd == fg
        )

    def _is_app_window(self, hwnd: int) -> bool:
        u = self.api.user32
        if not u.IsWindowVisible(hwnd) or u.GetWindow(hwnd, GW_OWNER):
            return False
        ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW and not ex & WS_EX_APPWINDOW:
            return False
        return not self._cloaked(hwnd) and self._pid(hwnd) != self._own_pid

    def list_windows(self) -> list[WindowInfo]:
        handles: list[int] = []
        proc_type = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)  # type: ignore[attr-defined]

        def each(hwnd: Any, _l: Any) -> bool:
            if hwnd:
                handles.append(int(hwnd))
            return True

        self.api.user32.EnumWindows(proc_type(each), 0)  # top of z-order first
        fg = self.foreground()
        out = []
        for h in handles:
            if self._is_app_window(h):
                info = self._info(h, fg)
                if info is not None:
                    out.append(info)
        return out

    def get_window(self, handle: int) -> Optional[WindowInfo]:
        if not self.api.user32.IsWindow(handle) or not self._is_app_window(handle):
            return None
        return self._info(handle, self.foreground())

    def foreground(self) -> Optional[int]:
        h = self.api.user32.GetForegroundWindow()
        return int(h) if h else None

    def _require(self, handle: int) -> None:
        if not self.api.user32.IsWindow(handle):
            raise HandsError(ErrorCode.NO_WINDOW, "That window is gone.")

    def move(self, handle: int, rect: Rect) -> None:
        self._require(handle)
        u = self.api.user32
        if u.IsIconic(handle) or u.IsZoomed(handle):
            u.ShowWindow(handle, SW_RESTORE)
        for _ in range(2):  # a DPI change on another monitor resizes once more
            target = frame_to_window_rect(
                rect, self._window_rect(handle), self._frame(handle)
            )
            u.SetWindowPos(
                handle,
                None,
                target.x,
                target.y,
                target.width,
                target.height,
                SWP_NOZORDER | SWP_NOACTIVATE,
            )
            if self._frame(handle).close_to(rect, 2):
                break

    def set_state(self, handle: int, state: WindowState) -> None:
        self._require(handle)
        cmd = {
            WindowState.MINIMIZED: SW_MINIMIZE,
            WindowState.MAXIMIZED: SW_MAXIMIZE,
            WindowState.NORMAL: SW_RESTORE,
        }[state]
        self.api.user32.ShowWindow(handle, cmd)

    def get_placement(self, handle: int) -> dict[str, Any]:
        self._require(handle)
        wp = self._placement(handle)
        r = wp.rcNormalPosition
        return {
            "state": self._state(handle).value,
            "flags": int(wp.flags),
            "normal": [r.left, r.top, r.right, r.bottom],
            "min": [wp.ptMinPosition.x, wp.ptMinPosition.y],
            "max": [wp.ptMaxPosition.x, wp.ptMaxPosition.y],
        }

    def set_placement(self, handle: int, placement: Mapping[str, Any]) -> None:
        self._require(handle)
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        wp.flags = int(placement.get("flags", 0)) & WPF_RESTORETOMAXIMIZED
        state = WindowState(placement["state"])
        wp.showCmd = {
            WindowState.MINIMIZED: SW_SHOWMINIMIZED,
            WindowState.MAXIMIZED: SW_MAXIMIZE,
            WindowState.NORMAL: SW_SHOWNORMAL,
        }[state]
        wp.ptMinPosition = POINT(*placement["min"])
        wp.ptMaxPosition = POINT(*placement["max"])
        wp.rcNormalPosition = W.RECT(*placement["normal"])
        self.api.user32.SetWindowPlacement(handle, ctypes.byref(wp))

    def focus(self, handle: int) -> bool:
        """Bring a window to the front despite the foreground lock: tap an
        unassigned key (counts as input), attach to the foreground thread."""
        self._require(handle)
        u, k = self.api.user32, self.api.kernel32
        if u.IsIconic(handle):
            u.ShowWindow(handle, SW_RESTORE)
        fg = u.GetForegroundWindow()
        me = k.GetCurrentThreadId()
        them = u.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(them and them != me and u.AttachThreadInput(me, them, True))
        try:
            u.keybd_event(0xE8, 0, 0, 0)
            u.keybd_event(0xE8, 0, 2, 0)
            u.BringWindowToTop(handle)
            u.SetForegroundWindow(handle)
        finally:
            if attached:
                u.AttachThreadInput(me, them, False)
        return self.foreground() == handle

    def close(self, handle: int) -> None:
        self._require(handle)
        self.api.user32.PostMessageW(handle, WM_CLOSE, 0, 0)


def virtual_screen(api: Win32) -> Rect:
    """The bounding rect of all monitors (SM_X/Y/CX/CYVIRTUALSCREEN)."""
    m: Callable[[int], int] = api.user32.GetSystemMetrics
    return Rect(m(76), m(77), m(78), m(79))


__all__ = [
    "MONITORINFOEXW",
    "WINDOWPLACEMENT",
    "Win32",
    "Win32WindowManager",
    "display_number",
    "rect_of",
    "virtual_screen",
]

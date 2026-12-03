"""Kairo Eyes: screen capture, OCR and the on-screen drawing toolkit.

Entry point for the core: :func:`build_providers`.
"""

from __future__ import annotations

import logging
import sys
from typing import Any, Literal

from kairo.assistant.contracts import ToolProvider
from kairo.eyes.capture import (
    Capture,
    CaptureError,
    FakeCapture,
    FakeElement,
    FakeScene,
    MonitorRef,
    ScreenCapturer,
    WindowRef,
)
from kairo.eyes.geometry import Monitor, Point, Rect, VirtualDesktop
from kairo.eyes.ocr import FakeOcr, OcrEngine, OcrResult, OcrWord, build_ocr
from kairo.eyes.providers import OverlayProvider, Publish, ScreenProvider

__all__ = [
    "Capture",
    "CaptureError",
    "FakeCapture",
    "FakeElement",
    "FakeOcr",
    "FakeScene",
    "Monitor",
    "MonitorRef",
    "OcrEngine",
    "OcrResult",
    "OcrWord",
    "OverlayProvider",
    "Point",
    "Rect",
    "ScreenCapturer",
    "ScreenProvider",
    "UnavailableCapture",
    "VirtualDesktop",
    "WindowRef",
    "build_providers",
]

logger = logging.getLogger(__name__)


class UnavailableCapture:
    """Stand-in when real capture cannot run (non-Windows, missing ``mss``)."""

    name = "unavailable"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def desktop(self) -> VirtualDesktop:
        return VirtualDesktop.single()

    async def capture_screen(self, monitor: MonitorRef = None) -> Capture:
        raise CaptureError(self.reason)

    async def capture_window(self, window: WindowRef = None) -> Capture:
        raise CaptureError(self.reason)

    async def capture_region(self, rect: Rect) -> Capture:
        raise CaptureError(self.reason)


def _real_capture() -> ScreenCapturer:
    if sys.platform != "win32":
        return UnavailableCapture("screen capture is only available on Windows")
    try:
        from kairo.eyes.capture_windows import WindowsCapture

        return WindowsCapture()
    except CaptureError as exc:
        logger.warning("screen capture unavailable: %s", exc)
        return UnavailableCapture(str(exc))


def build_providers(
    *,
    publish: Publish | None = None,
    platform: Literal["auto", "windows", "fake"] = "auto",
    fake: bool = False,
    bus: Any = None,
    capture: ScreenCapturer | None = None,
    ocr: OcrEngine | None = None,
    scene: FakeScene | None = None,
    **_unused: Any,
) -> list[ToolProvider]:
    """Build the Eyes tool providers.

    ``publish(topic, payload)`` receives ``ui.draw`` events (sync or async;
    the core passes its bus ``publish``). ``fake=True`` or ``platform="fake"``
    gives a deterministic fake screen (:meth:`FakeScene.demo`) and fake OCR.
    ``bus`` (optional) lets teach-me sessions follow ``overlay.step`` /
    ``overlay.done`` from the overlay. Unknown keyword arguments are ignored so
    the core can pass its whole factory pool.
    """
    if platform not in ("auto", "windows", "fake"):
        raise ValueError("platform must be 'auto', 'windows' or 'fake'")
    use_fake = fake or platform == "fake"
    if capture is None:
        if use_fake:
            scene = scene if scene is not None else FakeScene.demo()
            capture = FakeCapture(scene)
        else:
            capture = _real_capture()
    if ocr is None:
        if use_fake:
            ocr = FakeOcr(
                scene if scene is not None else getattr(capture, "scene", None)
            )
        elif capture.name != "unavailable":
            ocr = build_ocr("windows")
    screen = ScreenProvider(capture, ocr)
    overlay = OverlayProvider(publish, capture.desktop, screen=screen, bus=bus)
    return [overlay, screen]

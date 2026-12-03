# ruff: noqa: E501
"""Real capture and OCR on a Windows desktop (windows-latest CI / laptop)."""

from __future__ import annotations

import sys

import pytest

pytestmark = [
    pytest.mark.windows_only,
    pytest.mark.skipif(sys.platform != "win32", reason="needs a Windows desktop"),
]


@pytest.mark.asyncio
async def test_capture_primary_monitor_and_region():
    from kairo.eyes.capture_windows import WindowsCapture
    from kairo.eyes.geometry import Rect

    cap = WindowsCapture(backend="mss")
    desk = cap.desktop()
    shot = await cap.capture_screen(0)
    assert shot.size == (int(desk.monitors[0].rect.w), int(desk.monitors[0].rect.h))
    region = await cap.capture_region(Rect(0, 0, 64, 48))
    assert region.size == (64, 48)


@pytest.mark.asyncio
async def test_windows_ocr_reads_rendered_text():
    pytest.importorskip("winrt.windows.media.ocr")
    pil = pytest.importorskip("PIL.Image")
    import io

    from PIL import ImageDraw, ImageFont

    from kairo.eyes.geometry import Point
    from kairo.eyes.ocr_windows import WindowsOcr

    img = pil.new("RGB", (400, 80), "white")
    ImageDraw.Draw(img).text(
        (10, 20), "Kairo sees", fill="black", font=ImageFont.load_default(size=32)
    )
    buf = io.BytesIO()
    img.save(buf, "PNG")
    res = await WindowsOcr().recognize(buf.getvalue(), origin=Point(100, 100))
    assert "Kairo" in res.text
    assert res.words[0].rect.x >= 100

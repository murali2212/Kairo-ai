# ruff: noqa: E501
"""Fake capture, PNG helpers, OCR types and the real-engine converters."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from kairo.eyes.capture import (
    CaptureError,
    FakeCapture,
    FakeElement,
    FakeScene,
    check_region,
    resolve_monitor,
)
from kairo.eyes.geometry import Monitor, Point, Rect, VirtualDesktop
from kairo.eyes.ocr import (
    FakeOcr,
    OcrLine,
    OcrResult,
    OcrWord,
    build_ocr,
    split_line_into_words,
)
from kairo.eyes.ocr_rapid import convert_rapid_result
from kairo.eyes.ocr_windows import convert_winrt_result
from kairo.eyes.png import PngError, encode_rgb, png_size


def test_png_roundtrip_size_and_errors():
    data = encode_rgb(3, 2, bytes(range(18)))
    assert png_size(data) == (3, 2)
    with pytest.raises(PngError):
        png_size(b"not a png at all, sorry....")
    with pytest.raises(PngError):
        encode_rgb(2, 2, b"\x00" * 5)
    with pytest.raises(PngError):
        encode_rgb(0, 2, b"")


def test_png_pixels_decode_with_pillow():
    pil = pytest.importorskip("PIL.Image")
    import io

    data = encode_rgb(2, 1, bytes([255, 0, 0, 0, 0, 255]))
    img = pil.open(io.BytesIO(data)).convert("RGB")
    assert img.getpixel((0, 0)) == (255, 0, 0)
    assert img.getpixel((1, 0)) == (0, 0, 255)


@pytest.mark.asyncio
async def test_fake_capture_is_deterministic_and_geometric():
    cap = FakeCapture()
    a = await cap.capture_region(Rect(230, 210, 300, 80))
    b = await cap.capture_region(Rect(230, 210, 300, 80))
    assert a.png == b.png
    assert a.size == (300, 80)
    assert a.rect == Rect(230, 210, 300, 80)
    assert a.target == "region" and a.monitor == 0 and a.backend == "fake"
    other = await cap.capture_region(Rect(0, 0, 300, 80))
    assert other.png != a.png
    out = a.to_output()
    assert out["mime"] == "image/png" and out["rect"]["w"] == 300
    assert cap.calls[0] == ("region", Rect(230, 210, 300, 80))


@pytest.mark.asyncio
async def test_fake_capture_draws_elements():
    pil = pytest.importorskip("PIL.Image")
    import io

    scene = FakeScene(
        desktop=VirtualDesktop.single(100, 50),
        elements=[FakeElement(Rect(10, 10, 20, 10), "x", (200, 10, 20))],
    )
    shot = await FakeCapture(scene).capture_screen()
    img = pil.open(io.BytesIO(shot.png)).convert("RGB")
    assert img.getpixel((15, 15)) == (200, 10, 20)
    assert img.getpixel((5, 5)) == (18, 22, 34)


@pytest.mark.asyncio
async def test_fake_capture_screen_window_and_monitors():
    cap = FakeCapture()
    shot = await cap.capture_screen()  # monitor under the foreground window
    assert shot.monitor == 0 and shot.rect == Rect(0, 0, 1920, 1080)
    second = await cap.capture_screen(1)
    assert second.rect == Rect(1920, -180, 2560, 1440) and second.scale == 1.5
    win = await cap.capture_window("explor")
    assert win.window_title == "Explorer" and win.monitor == 1
    fg = await cap.capture_window()
    assert fg.window_title == "Settings"
    by_handle = await cap.capture_window(1)
    assert by_handle.window_title == "Explorer"
    with pytest.raises(CaptureError):
        await cap.capture_window("nope")
    with pytest.raises(CaptureError):
        await cap.capture_window(9)
    with pytest.raises(CaptureError):
        await cap.capture_screen(5)
    with pytest.raises(CaptureError):
        await cap.capture_region(Rect(-5000, -5000, 10, 10))


@pytest.mark.asyncio
async def test_fake_capture_without_foreground():
    cap = FakeCapture(FakeScene(desktop=VirtualDesktop.single(64, 64)))
    with pytest.raises(CaptureError):
        await cap.capture_window()
    shot = await cap.capture_screen()
    assert shot.size == (64, 64)
    whole = await cap.capture_screen("all")
    assert whole.monitor is None


def test_check_region_and_resolve_monitor():
    desk = VirtualDesktop.single(100, 100)
    assert check_region(Rect(-10, -10, 50.6, 50.6), desk) == Rect(0, 0, 41, 41)
    with pytest.raises(CaptureError):
        check_region(Rect(200, 200, 5, 5), desk)
    huge = VirtualDesktop.single(20000, 20000)
    with pytest.raises(CaptureError):
        check_region(Rect(0, 0, 20000, 20000), huge)
    with pytest.raises(CaptureError):
        resolve_monitor(desk, "first", None)  # type: ignore[arg-type]
    assert resolve_monitor(desk, None, None) == (0, Rect(0, 0, 100, 100))


def test_split_line_into_words_is_proportional():
    words = split_line_into_words("ab cd", Rect(0, 0, 50, 10))
    assert [w.text for w in words] == ["ab", "cd"]
    assert words[0].rect == Rect(0, 0, 20, 10)
    assert words[1].rect == Rect(30, 0, 20, 10)
    assert split_line_into_words("   ", Rect(0, 0, 5, 5)) == ()


def test_ocr_result_find_phrases():
    line = OcrLine(
        split_line_into_words("Turn on Night light now", Rect(0, 0, 230, 20))
    )
    other = OcrLine((OcrWord("night,", Rect(0, 50, 30, 10)),))
    res = OcrResult([line, other], "en", "t")
    assert res.text == "Turn on Night light now\nnight,"
    hits = res.find("night LIGHT")
    assert len(hits) == 1
    assert hits[0].x == pytest.approx(80) and hits[0].x2 == pytest.approx(190)
    assert len(res.find("night")) == 2
    assert res.find("lig") and res.find("  ") == [] and res.find("absent") == []
    d = res.to_dict()
    assert d["lines"][0]["words"][0]["text"] == "Turn"


@pytest.mark.asyncio
async def test_fake_ocr_reads_only_the_captured_region():
    scene = FakeScene.demo()
    cap, ocr = FakeCapture(scene), FakeOcr(scene)
    shot = await cap.capture_window("Settings")
    result = await ocr.recognize(shot.png, origin=shot.origin)
    assert [ln.text for ln in result.lines] == [
        "Settings",
        "Night light",
        "Off",
        "Display resolution",
    ]
    rect = result.find("Night light")[0]
    assert Rect(240, 220, 220, 44).contains_rect(rect)
    assert result.engine == "fake" and result.language == "en"
    other = await cap.capture_screen(1)
    res2 = await ocr.recognize(other.png, origin=other.origin)
    assert res2.text == "Downloads folder"


def test_convert_winrt_result_scales_and_offsets():
    box = SimpleNamespace(x=10, y=5, width=20, height=8)
    fake = SimpleNamespace(
        lines=[
            SimpleNamespace(words=[SimpleNamespace(text="Hi", bounding_rect=box)]),
            SimpleNamespace(words=[SimpleNamespace(text=" ", bounding_rect=box)]),
        ]
    )
    res = convert_winrt_result(
        fake, origin=Point(100, 200), scale=2.0, language="en-US", elapsed_ms=3
    )
    assert len(res.lines) == 1
    assert res.words[0].rect == Rect(120, 210, 40, 16)
    assert res.engine == "winrt" and res.language == "en-US"


def test_convert_rapid_result():
    rows = [
        [[[0, 40], [50, 40], [50, 60], [0, 60]], "second line", 0.8],
        [[[0, 0], [40, 0], [40, 20], [0, 20]], "first", 0.9],
        [[[0, 0], [1, 0], [1, 1], [0, 1]], "  ", 0.5],
    ]
    res = convert_rapid_result(rows, origin=Point(10, 10), elapsed_ms=1)
    assert [ln.text for ln in res.lines] == ["first", "second line"]
    assert res.lines[0].rect == Rect(10, 10, 40, 20)
    assert res.lines[1].words[0].confidence == pytest.approx(0.8)
    assert convert_rapid_result(None, origin=Point(0, 0), elapsed_ms=0).lines == []


def test_build_ocr_choices():
    assert isinstance(build_ocr("fake"), FakeOcr)
    if sys.platform != "win32":
        # WinRT is Windows-only; RapidOCR is absent in the test venv.
        pytest.importorskip("pytest")
        engine = build_ocr("windows")
        assert engine is None or engine.name == "rapidocr"


def test_windows_backends_refuse_off_windows():
    if sys.platform == "win32":
        pytest.skip("Linux-only check")
    from kairo.eyes.capture_windows import WindowsCapture
    from kairo.eyes.ocr import OcrError
    from kairo.eyes.ocr_windows import WindowsOcr

    with pytest.raises(CaptureError):
        WindowsCapture()
    with pytest.raises(OcrError):
        WindowsOcr()


def test_monitor_to_dict():
    assert Monitor(Rect(0, 0, 1, 1)).to_dict()["primary"] is False

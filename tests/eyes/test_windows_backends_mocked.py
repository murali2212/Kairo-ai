"""Windows capture/OCR logic driven through stand-ins for mss, dxcam and WinRT.

The real Win32/WinRT calls are covered by ``test_windows_live.py`` on Windows.
"""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest

from kairo.eyes.capture import CaptureError
from kairo.eyes.geometry import Point, Rect
from kairo.eyes.png import encode_rgb, png_size

MONITORS = [
    {"left": -1280, "top": 0, "width": 3200, "height": 1080},
    {"left": 0, "top": 0, "width": 1920, "height": 1080},
    {"left": -1280, "top": 0, "width": 1280, "height": 1024},
]


class FakeShot:
    def __init__(self, box):
        self.size = (box["width"], box["height"])
        self.rgb = bytes([7, 8, 9]) * (box["width"] * box["height"])


class FakeMss:
    grabs: list[dict] = []

    def __enter__(self):
        self.monitors = MONITORS
        return self

    def __exit__(self, *exc):
        return False

    def grab(self, box):
        FakeMss.grabs.append(box)
        return FakeShot(box)


@pytest.fixture
def win(monkeypatch):
    mss = types.ModuleType("mss")
    mss.mss = FakeMss
    tools = types.ModuleType("mss.tools")
    tools.to_png = lambda rgb, size: encode_rgb(size[0], size[1], rgb)
    mss.tools = tools
    monkeypatch.setitem(sys.modules, "mss", mss)
    monkeypatch.setitem(sys.modules, "mss.tools", tools)
    monkeypatch.setitem(sys.modules, "dxcam", None)  # not installed
    import kairo.eyes.capture_windows as cw

    monkeypatch.setattr(cw.sys, "platform", "win32")
    monkeypatch.setattr(cw, "_ensure_dpi_awareness", lambda: None)
    monkeypatch.setattr(cw, "_monitor_scale", lambda rect: 1.25 if rect.x < 0 else 1.0)
    windows = {
        11: ("Notepad", Rect(100, 100, 400, 300)),
        22: ("Big", Rect(-1300, -10, 900, 500)),
    }
    monkeypatch.setattr(
        cw,
        "_find_window",
        lambda ref: (
            11
            if ref in (None, "note", 11)
            else (22 if ref == "big" else (_ for _ in ()).throw(CaptureError("nope")))
        ),
    )
    monkeypatch.setattr(cw, "_window_rect", lambda h: windows[h][1])
    monkeypatch.setattr(cw, "_window_title", lambda h: windows[h][0])
    FakeMss.grabs = []
    return cw


def test_desktop_layout(win):
    cap = win.WindowsCapture()
    desk = cap.desktop()
    assert [m.rect for m in desk.monitors] == [
        Rect(0, 0, 1920, 1080),
        Rect(-1280, 0, 1280, 1024),
    ]
    assert desk.primary.rect.x == 0 and desk.monitors[1].scale == 1.25


@pytest.mark.asyncio
async def test_captures_use_mss_with_virtual_coordinates(win):
    cap = win.WindowsCapture()
    shot = await cap.capture_screen()  # foreground (Notepad) is on monitor 0
    assert (
        shot.monitor == 0
        and shot.backend == "mss"
        and png_size(shot.png) == (1920, 1080)
    )
    left = await cap.capture_screen(1)
    assert left.rect == Rect(-1280, 0, 1280, 1024) and left.scale == 1.25
    whole = await cap.capture_screen("all")
    assert whole.monitor is None and whole.rect.w == 3200
    window = await cap.capture_window("note")
    assert window.window_title == "Notepad" and window.size == (400, 300)
    clipped = await cap.capture_window("big")
    assert clipped.rect == Rect(-1280, 0, 880, 490)  # clipped to the desktop
    region = await cap.capture_region(Rect(10, 20, 30, 40))
    assert region.target == "region" and FakeMss.grabs[-1] == {
        "left": 10,
        "top": 20,
        "width": 30,
        "height": 40,
    }
    with pytest.raises(CaptureError):
        await cap.capture_window("missing")


@pytest.mark.asyncio
async def test_foreground_lookup_failure_falls_back_to_primary(win, monkeypatch):
    def no_window(ref):
        raise CaptureError("none")

    monkeypatch.setattr(win, "_find_window", no_window)
    shot = await win.WindowsCapture().capture_screen()
    assert shot.monitor == 0


def test_dxcam_backend(win, monkeypatch):
    frames = []

    class Cam:
        width, height = 1920, 1080

        def grab(self, region):
            frames.append(region)
            return SimpleNamespace(
                shape=(region[3] - region[1], region[2] - region[0], 3),
                tobytes=lambda: bytes(
                    3 * (region[3] - region[1]) * (region[2] - region[0])
                ),
            )

    dx = types.ModuleType("dxcam")
    dx.create = lambda output_idx, output_color: Cam()
    monkeypatch.setitem(sys.modules, "dxcam", dx)
    cap = win.WindowsCapture(backend="auto")
    desk = cap.desktop()
    png, backend = cap._grab(Rect(10, 10, 20, 20), desk, 0)
    assert (
        backend == "dxcam"
        and png_size(png) == (20, 20)
        and frames == [(10, 10, 30, 30)]
    )
    # Spanning two monitors -> falls back to mss.
    _, backend = cap._grab(Rect(-10, 10, 20, 20), desk, None)
    assert backend == "mss"
    # Size mismatch on monitor 1 -> mss; forced dxcam -> error.
    _, backend = cap._grab(Rect(-100, 10, 20, 20), desk, 1)
    assert backend == "mss"
    forced = win.WindowsCapture(backend="dxcam")
    with pytest.raises(CaptureError):
        forced._grab(Rect(-100, 10, 20, 20), desk, 1)


def test_dxcam_no_new_frame_falls_back(win, monkeypatch):
    class Cam:
        width, height = 1920, 1080

        def grab(self, region):
            return None

    dx = types.ModuleType("dxcam")
    dx.create = lambda output_idx, output_color: Cam()
    monkeypatch.setitem(sys.modules, "dxcam", dx)
    cap = win.WindowsCapture()
    _, backend = cap._grab(Rect(0, 0, 5, 5), cap.desktop(), 0)
    assert backend == "mss"

    def broken(**kw):
        raise OSError("DXGI lost")

    dx.create = broken
    cap2 = win.WindowsCapture()
    _, backend = cap2._grab(Rect(0, 0, 5, 5), cap2.desktop(), 0)
    assert backend == "mss"


# ---------------------------------------------------------------------------
# WinRT OCR with stand-in projections
# ---------------------------------------------------------------------------


class _Awaitable:
    def __init__(self, value):
        self.value = value

    def __await__(self):
        if False:
            yield
        return self.value


@pytest.fixture
def winrt(monkeypatch):
    calls: dict = {}

    class Engine:
        max_image_dimension = 100
        recognizer_language = SimpleNamespace(language_tag="en-US")

        @staticmethod
        def try_create_from_user_profile_languages():
            return Engine()

        @staticmethod
        def try_create_from_language(lang):
            calls["language"] = lang.tag
            return Engine()

        def recognize_async(self, bitmap):
            calls["bitmap"] = bitmap
            box = SimpleNamespace(x=5, y=5, width=10, height=4)
            word = SimpleNamespace(text="Hello", bounding_rect=box)
            return _Awaitable(SimpleNamespace(lines=[SimpleNamespace(words=[word])]))

    class Transform:
        scaled_width = scaled_height = 0
        interpolation_mode = None

    class Decoder:
        @staticmethod
        def create_async(stream):
            return _Awaitable(Decoder())

        def get_software_bitmap_async(self, *args):
            calls["transform"] = args[2]
            return _Awaitable("bitmap")

    class Writer:
        def __init__(self, stream):
            pass

        def write_bytes(self, data):
            calls["bytes"] = len(data)

        def store_async(self):
            return _Awaitable(None)

        def detach_stream(self):
            pass

    class Stream:
        def seek(self, n):
            calls["seek"] = n

    mods = {
        "winrt": types.ModuleType("winrt"),
        "winrt.windows": types.ModuleType("winrt.windows"),
        "winrt.windows.media": types.ModuleType("winrt.windows.media"),
        "winrt.windows.media.ocr": types.ModuleType("winrt.windows.media.ocr"),
        "winrt.windows.globalization": types.ModuleType("winrt.windows.globalization"),
        "winrt.windows.graphics": types.ModuleType("winrt.windows.graphics"),
        "winrt.windows.graphics.imaging": types.ModuleType(
            "winrt.windows.graphics.imaging"
        ),
        "winrt.windows.storage": types.ModuleType("winrt.windows.storage"),
        "winrt.windows.storage.streams": types.ModuleType(
            "winrt.windows.storage.streams"
        ),
    }
    mods["winrt.windows.media.ocr"].OcrEngine = Engine
    mods["winrt.windows.globalization"].Language = lambda tag: SimpleNamespace(tag=tag)
    img = mods["winrt.windows.graphics.imaging"]
    img.BitmapDecoder = Decoder
    img.BitmapTransform = Transform
    for name in (
        "BitmapAlphaMode",
        "BitmapInterpolationMode",
        "BitmapPixelFormat",
        "ColorManagementMode",
        "ExifOrientationMode",
    ):
        setattr(
            img,
            name,
            SimpleNamespace(
                PREMULTIPLIED=1,
                FANT=2,
                BGRA8=3,
                DO_NOT_COLOR_MANAGE=4,
                IGNORE_EXIF_ORIENTATION=5,
            ),
        )
    mods["winrt.windows.storage.streams"].DataWriter = Writer
    mods["winrt.windows.storage.streams"].InMemoryRandomAccessStream = Stream
    for k, v in mods.items():
        monkeypatch.setitem(sys.modules, k, v)
    import kairo.eyes.ocr_windows as ow

    monkeypatch.setattr(ow.sys, "platform", "win32")
    return ow, calls


@pytest.mark.asyncio
async def test_winrt_ocr_downscales_and_maps_boxes(winrt):
    ow, calls = winrt
    engine = ow.WindowsOcr()
    assert engine.language == "en-US"
    png = encode_rgb(200, 50, bytes(200 * 50 * 3))
    res = await engine.recognize(png, origin=Point(1000, 0))
    assert (
        calls["transform"].scaled_width == 100
        and calls["transform"].scaled_height == 25
    )
    assert res.words[0].rect == Rect(1010, 10, 20, 8)  # scale 2 + origin
    assert res.engine == "winrt" and calls["seek"] == 0
    small = await engine.recognize(encode_rgb(10, 10, bytes(300)))
    assert small.words[0].rect == Rect(5, 5, 10, 4)
    ow.WindowsOcr("de-DE")
    assert calls["language"] == "de-DE"


def test_winrt_ocr_without_language_pack(winrt, monkeypatch):
    ow, _ = winrt
    engine_cls = sys.modules["winrt.windows.media.ocr"].OcrEngine
    monkeypatch.setattr(
        engine_cls, "try_create_from_user_profile_languages", staticmethod(lambda: None)
    )
    from kairo.eyes.ocr import OcrError

    with pytest.raises(OcrError, match="language pack"):
        ow.WindowsOcr()


@pytest.mark.asyncio
async def test_rapidocr_wrapper(monkeypatch):
    mod = types.ModuleType("rapidocr_onnxruntime")

    class RapidOCR:
        def __call__(self, png):
            if png == b"boom":
                raise RuntimeError("bad image")
            return [[[[0, 0], [30, 0], [30, 10], [0, 10]], "ok go", 0.9]], 0.01

    mod.RapidOCR = RapidOCR
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", mod)
    from kairo.eyes.ocr import OcrError, build_ocr
    from kairo.eyes.ocr_rapid import RapidOcr

    res = await RapidOcr().recognize(b"png", origin=Point(5, 5))
    assert res.text == "ok go" and res.words[0].rect.x == 5
    with pytest.raises(OcrError):
        await RapidOcr().recognize(b"boom")
    assert build_ocr("windows", prefer=["rapidocr"]).name == "rapidocr"


def test_build_providers_windows_paths(win, monkeypatch):
    import kairo.eyes as eyes

    monkeypatch.setattr(eyes.sys, "platform", "win32")
    overlay, screen = eyes.build_providers(platform="windows")
    assert screen.capture.name == "windows"

    def fail():
        raise CaptureError("mss missing")

    monkeypatch.setattr(win, "WindowsCapture", fail)
    _, screen = eyes.build_providers(platform="windows")
    assert screen.capture.name == "unavailable" and screen.ocr is None

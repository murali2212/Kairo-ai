"""``Windows.Media.Ocr`` through the PyWinRT projections (lazy, Windows only).

Install (Windows): ``pip install winrt-runtime winrt-Windows.Media.Ocr
winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams
winrt-Windows.Foundation winrt-Windows.Foundation.Collections
winrt-Windows.Globalization``.

The engine decodes the PNG with ``BitmapDecoder``, downsizes images larger
than ``OcrEngine.max_image_dimension`` (and maps the boxes back), runs
``recognize_async`` and converts each word's ``bounding_rect`` into
virtual-desktop pixels.

Unverified in the Linux container: the WinRT calls themselves. The conversion
logic around them is tested with stand-in objects.
"""

from __future__ import annotations

import sys
import time
from typing import Any

from kairo.eyes.geometry import Point, Rect
from kairo.eyes.ocr import OcrError, OcrLine, OcrResult, OcrWord
from kairo.eyes.png import png_size

__all__ = ["WindowsOcr", "convert_winrt_result"]


def convert_winrt_result(
    result: Any, *, origin: Point, scale: float, language: str, elapsed_ms: float
) -> OcrResult:
    """Turn a WinRT ``OcrResult`` into ours.

    ``scale`` is ``original_size / ocr_input_size`` (1.0 when not downsized).
    """
    lines: list[OcrLine] = []
    for line in result.lines:
        words = []
        for word in line.words:
            text = str(word.text).strip()
            if not text:
                continue
            box = word.bounding_rect
            words.append(
                OcrWord(
                    text,
                    Rect(
                        origin.x + float(box.x) * scale,
                        origin.y + float(box.y) * scale,
                        float(box.width) * scale,
                        float(box.height) * scale,
                    ),
                )
            )
        if words:
            lines.append(OcrLine(tuple(words)))
    return OcrResult(lines, language, "winrt", elapsed_ms)


class WindowsOcr:
    """Offline OCR with the OS engine for the user's profile languages."""

    name = "winrt"

    def __init__(self, language: str | None = None) -> None:
        if sys.platform != "win32":
            raise OcrError("Windows.Media.Ocr needs Windows")
        try:
            from winrt.windows.media.ocr import OcrEngine
        except ImportError as exc:
            raise OcrError(
                "Windows OCR needs the 'winrt-Windows.Media.Ocr' packages"
            ) from exc
        if language:
            from winrt.windows.globalization import Language

            engine = OcrEngine.try_create_from_language(Language(language))
        else:
            engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise OcrError(
                "no OCR language pack is installed (Settings > Time & language)"
            )
        self._engine = engine
        self._max_dim = int(OcrEngine.max_image_dimension)
        self.language = str(engine.recognizer_language.language_tag)

    async def recognize(self, png: bytes, *, origin: Point = Point(0, 0)) -> OcrResult:
        from winrt.windows.graphics.imaging import (
            BitmapAlphaMode,
            BitmapDecoder,
            BitmapInterpolationMode,
            BitmapPixelFormat,
            BitmapTransform,
            ColorManagementMode,
            ExifOrientationMode,
        )
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

        start = time.perf_counter()
        width, height = png_size(png)
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(png)
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)

        scale = 1.0
        transform = BitmapTransform()
        longest = max(width, height)
        if longest > self._max_dim:
            scale = longest / self._max_dim
            transform.scaled_width = max(1, int(width / scale))
            transform.scaled_height = max(1, int(height / scale))
            transform.interpolation_mode = BitmapInterpolationMode.FANT
        bitmap = await decoder.get_software_bitmap_async(
            BitmapPixelFormat.BGRA8,
            BitmapAlphaMode.PREMULTIPLIED,
            transform,
            ExifOrientationMode.IGNORE_EXIF_ORIENTATION,
            ColorManagementMode.DO_NOT_COLOR_MANAGE,
        )
        try:
            result = await self._engine.recognize_async(bitmap)
        except OSError as exc:
            raise OcrError(f"Windows OCR failed: {exc}") from exc
        return convert_winrt_result(
            result,
            origin=origin,
            scale=scale,
            language=self.language,
            elapsed_ms=(time.perf_counter() - start) * 1000.0,
        )

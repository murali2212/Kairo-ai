"""Optional cross-platform OCR fallback using ``rapidocr-onnxruntime``.

Install: ``pip install rapidocr-onnxruntime`` (pulls ONNX Runtime and OpenCV,
about 60 MB). It reports one box per text line; word boxes are estimated by
splitting the line proportionally to character counts.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Sequence

from kairo.eyes.geometry import Point, bounding_rect
from kairo.eyes.ocr import OcrError, OcrLine, OcrResult, split_line_into_words

__all__ = ["RapidOcr", "convert_rapid_result"]


def convert_rapid_result(
    rows: Sequence[Any] | None, *, origin: Point, elapsed_ms: float
) -> OcrResult:
    """``rows`` is RapidOCR's ``[[box(4 points), text, score], ...]`` (or None)."""
    lines: list[OcrLine] = []
    for row in rows or ():
        box, text, score = row[0], str(row[1]), float(row[2])
        if not text.strip():
            continue
        rect = bounding_rect(Point(float(x), float(y)) for x, y in box)
        rect = rect.translate(origin.x, origin.y)
        words = split_line_into_words(text, rect, score)
        if words:
            lines.append(OcrLine(words))
    lines.sort(key=lambda line: (round(line.rect.y / 8), line.rect.x))
    return OcrResult(lines, "", "rapidocr", elapsed_ms)


class RapidOcr:
    name = "rapidocr"

    def __init__(self) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise OcrError(
                "RapidOCR fallback needs 'rapidocr-onnxruntime' installed"
            ) from exc
        self._engine = RapidOCR()

    async def recognize(self, png: bytes, *, origin: Point = Point(0, 0)) -> OcrResult:
        start = time.perf_counter()
        try:
            rows, _elapsed = await asyncio.to_thread(self._engine, png)
        except Exception as exc:  # noqa: BLE001 - surface any engine failure
            raise OcrError(f"RapidOCR failed: {exc}") from exc
        return convert_rapid_result(
            rows, origin=origin, elapsed_ms=(time.perf_counter() - start) * 1000.0
        )


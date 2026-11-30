"""OCR protocol and result types, plus a fake that reads a :class:`FakeScene`.

Real engines:

* :class:`kairo.eyes.ocr_windows.WindowsOcr`: built-in ``Windows.Media.Ocr``
  (fast, offline). Needs ``winrt-Windows.Media.Ocr`` and friends.
* :class:`kairo.eyes.ocr_rapid.RapidOcr`: optional cross-platform fallback
  using ``rapidocr-onnxruntime``.

All word rectangles are returned in **virtual-desktop pixels**: the engine
adds the capture's origin to the image-relative boxes.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence, runtime_checkable

from kairo.eyes.capture import FakeScene
from kairo.eyes.geometry import Point, Rect
from kairo.eyes.png import png_size

__all__ = [
    "FakeOcr",
    "OcrEngine",
    "OcrError",
    "OcrLine",
    "OcrResult",
    "OcrWord",
    "build_ocr",
    "split_line_into_words",
]


class OcrError(RuntimeError):
    """Raised when OCR is unavailable or fails."""


@dataclass(frozen=True, slots=True)
class OcrWord:
    text: str
    rect: Rect
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "rect": self.rect.to_dict(),
            "confidence": self.confidence,
        }


@dataclass(frozen=True, slots=True)
class OcrLine:
    words: tuple[OcrWord, ...]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def rect(self) -> Rect:
        rect = self.words[0].rect
        for word in self.words[1:]:
            rect = rect.union(word.rect)
        return rect

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "rect": self.rect.to_dict(),
            "words": [w.to_dict() for w in self.words],
        }


_WORD_CHARS = re.compile(r"[^\w]+", re.UNICODE)


def _norm(token: str) -> str:
    return _WORD_CHARS.sub("", token.casefold())


@dataclass(slots=True)
class OcrResult:
    lines: list[OcrLine] = field(default_factory=list)
    language: str = ""
    engine: str = ""
    elapsed_ms: float = 0.0

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def words(self) -> list[OcrWord]:
        return [w for line in self.lines for w in line.words]

    def find(self, query: str) -> list[Rect]:
        """Rectangles of every occurrence of ``query`` (a word or phrase).

        Matching is case-insensitive, ignores punctuation, and only spans
        consecutive words on the same line.
        """
        needle = [t for t in (_norm(p) for p in query.split()) if t]
        if not needle:
            return []
        hits: list[Rect] = []
        for line in self.lines:
            tokens = [_norm(w.text) for w in line.words]
            n = len(needle)
            for start in range(len(tokens) - n + 1):
                window = tokens[start : start + n]
                if window[:-1] == needle[:-1] and window[-1].startswith(needle[-1]):
                    rect = line.words[start].rect
                    for word in line.words[start + 1 : start + n]:
                        rect = rect.union(word.rect)
                    hits.append(rect)
        return hits

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "language": self.language,
            "engine": self.engine,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "lines": [line.to_dict() for line in self.lines],
        }


@runtime_checkable
class OcrEngine(Protocol):
    name: str

    async def recognize(self, png: bytes, *, origin: Point = Point(0, 0)) -> OcrResult:
        """Read text from a PNG; ``origin`` is the image's virtual-desktop top-left."""


def split_line_into_words(
    text: str, rect: Rect, confidence: float = 1.0
) -> tuple[OcrWord, ...]:
    """Split a line box into per-word boxes, proportional to character counts.

    Used by engines that only report line boxes (RapidOCR) and by the fake.
    """
    parts = text.split()
    if not parts:
        return ()
    total_chars = sum(len(p) for p in parts) + (len(parts) - 1)
    unit = rect.w / total_chars if total_chars else 0.0
    words, cursor = [], rect.x
    for part in parts:
        width = len(part) * unit
        words.append(OcrWord(part, Rect(cursor, rect.y, width, rect.h), confidence))
        cursor += width + unit
    return tuple(words)


class FakeOcr:
    """Reads the text of :class:`FakeScene` elements inside the captured region.

    The PNG is only used for its size: together with ``origin`` it tells the
    fake which part of the virtual desktop was captured.
    """

    name = "fake"

    def __init__(self, scene: FakeScene | None = None) -> None:
        self.scene = scene if scene is not None else FakeScene.demo()

    async def recognize(self, png: bytes, *, origin: Point = Point(0, 0)) -> OcrResult:
        start = time.perf_counter()
        width, height = png_size(png)
        region = Rect(origin.x, origin.y, width, height)
        lines: list[OcrLine] = []
        for el in self.scene.elements:
            if not el.text.strip() or not region.contains_rect(el.rect):
                continue
            text_rect = el.rect.inflate(-min(8.0, el.rect.h / 4))
            words = split_line_into_words(el.text, text_rect, 0.99)
            lines.append(OcrLine(words))
        lines.sort(key=lambda line: (line.rect.y, line.rect.x))
        return OcrResult(
            lines, "en", self.name, (time.perf_counter() - start) * 1000.0
        )


def build_ocr(
    platform: str, *, scene: FakeScene | None = None, prefer: Sequence[str] = ()
) -> OcrEngine | None:
    """Best available OCR engine for ``platform`` (``"windows"`` or ``"fake"``).

    ``prefer`` may list ``"winrt"`` and/or ``"rapidocr"`` to change the order.
    Returns ``None`` when no engine can be loaded.
    """
    if platform == "fake":
        return FakeOcr(scene)
    order = list(prefer) or ["winrt", "rapidocr"]
    for name in order:
        try:
            if name == "winrt":
                from kairo.eyes.ocr_windows import WindowsOcr

                return WindowsOcr()
            if name == "rapidocr":
                from kairo.eyes.ocr_rapid import RapidOcr

                return RapidOcr()
        except OcrError:
            continue
    return None

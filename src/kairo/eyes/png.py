"""Minimal, dependency-free PNG helpers (encode raw RGB, read the size)."""

from __future__ import annotations

import struct
import zlib

__all__ = ["PngError", "encode_rgb", "png_size"]

_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class PngError(ValueError):
    """Raised for data that is not a PNG image."""


def _chunk(kind: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def encode_rgb(width: int, height: int, rgb: bytes, *, level: int = 6) -> bytes:
    """Encode tightly packed 8-bit RGB rows as a PNG (filter type 0)."""
    if width <= 0 or height <= 0:
        raise PngError("PNG dimensions must be positive")
    stride = width * 3
    if len(rgb) != stride * height:
        raise PngError(f"expected {stride * height} RGB bytes, got {len(rgb)}")
    raw = bytearray()
    for row in range(height):
        raw.append(0)
        raw += rgb[row * stride : (row + 1) * stride]
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        _SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(bytes(raw), level))
        + _chunk(b"IEND", b"")
    )


def png_size(data: bytes) -> tuple[int, int]:
    """Return ``(width, height)`` from a PNG's IHDR chunk."""
    if len(data) < 24 or not data.startswith(_SIGNATURE) or data[12:16] != b"IHDR":
        raise PngError("not a PNG image")
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)

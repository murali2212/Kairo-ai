"""Windows Recycle Bin: send to it with ``send2trash`` and restore from it.

Since Windows Vista each recycled item is a pair of files in
``<drive>:\\$Recycle.Bin\\<user SID>\\``:

* ``$R<id><ext>``: the item itself (a file or a whole folder);
* ``$I<id><ext>``: metadata, little-endian:
  ``int64 version`` (1 = Vista..8.1, 2 = Windows 10+), ``int64 size``,
  ``FILETIME deleted``, then for v1 a fixed 520-byte UTF-16 path, for v2 an
  ``int32`` path length in characters (including the NUL) and the path.

Restoring moves ``$R`` back to the original path and deletes ``$I``, which is
exactly what Explorer's "Restore" does. The format code is pure Python and
tested on Linux with synthesized bins.
"""

from __future__ import annotations

import ntpath
import os
import re
import shutil
import struct
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Sequence

from kairo.hands.api import ErrorCode, HandsError, TrashRecord

_EPOCH_AS_FILETIME = 116_444_736_000_000_000


def filetime_to_epoch(ft: int) -> float:
    return (ft - _EPOCH_AS_FILETIME) / 10_000_000


def epoch_to_filetime(ts: float) -> int:
    return int(ts * 10_000_000) + _EPOCH_AS_FILETIME


@dataclass(frozen=True, slots=True)
class IndexRecord:
    """Parsed ``$I`` file."""

    version: int
    size: int
    deleted_at: float
    original_path: str


def parse_index_record(data: bytes) -> IndexRecord:
    """Parse ``$I`` bytes; ``ValueError`` if malformed."""
    if len(data) < 24:
        raise ValueError("truncated $I record")
    version, size, ft = struct.unpack_from("<qqq", data, 0)
    if version == 1:
        raw = data[24 : 24 + 520]
    elif version == 2:
        if len(data) < 28:
            raise ValueError("truncated $I record")
        (chars,) = struct.unpack_from("<i", data, 24)
        if chars <= 0 or 28 + chars * 2 > len(data) + 2:
            raise ValueError("bad path length in $I record")
        raw = data[28 : 28 + chars * 2]
    else:
        raise ValueError(f"unknown $I version {version}")
    path = raw.decode("utf-16-le", "strict").split("\x00", 1)[0]
    if not path:
        raise ValueError("empty path in $I record")
    return IndexRecord(version, size, filetime_to_epoch(ft), path)


def encode_index_record(original_path: str, size: int, deleted_at: float) -> bytes:
    """Encode a version-2 ``$I`` record (what Windows 10/11 writes)."""
    encoded = (original_path + "\x00").encode("utf-16-le")
    return (
        struct.pack("<qqq", 2, size, epoch_to_filetime(deleted_at))
        + struct.pack("<i", len(encoded) // 2)
        + encoded
    )


def default_bins() -> list[str]:
    """The current user's ``$Recycle.Bin\\<SID>`` folders on every fixed drive.

    Other users' SID folders are not readable, so "readable and SID-shaped" is
    the current user's folder.
    """
    out = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = f"{letter}:\\$Recycle.Bin"
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            path = os.path.join(root, name)
            if re.fullmatch(r"S-1-5-21-[\d-]+", name) and os.access(path, os.R_OK):
                out.append(path)
    return out


def _send2trash(path: str) -> None:
    try:
        from send2trash import send2trash
    except ImportError as exc:
        raise HandsError(
            ErrorCode.UNAVAILABLE,
            "The Recycle Bin helper (send2trash) isn't installed.",
        ) from exc
    send2trash(path)


class WindowsRecycleBin:
    """Trash and restore through the real Recycle Bin.

    ``bins`` and ``trasher`` are injectable so the restore logic runs against a
    synthesized bin in tests.
    """

    def __init__(
        self,
        *,
        bins: Optional[Callable[[], Sequence[str]]] = None,
        trasher: Callable[[str], None] = _send2trash,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._bins = bins or default_bins
        self._trasher = trasher
        self._clock = clock

    def trash(self, path: str) -> TrashRecord:
        is_dir = os.path.isdir(path)
        started = self._clock()
        self._trasher(path)
        if os.path.lexists(path):
            raise HandsError(
                ErrorCode.FAILED, f"Windows didn't recycle {ntpath.basename(path)}."
            )
        found = self._find(path, since=started - 2.0)
        data = {"bin": found[0], "id": found[1]} if found else {}
        return TrashRecord(path, started, is_dir, data)

    def restore(self, record: TrashRecord) -> None:
        located = self._locate(record)
        if located is None:
            raise FileNotFoundError(
                f"{ntpath.basename(record.original_path)} is no longer in the "
                "Recycle Bin"
            )
        bin_dir, ident = located
        target = record.original_path
        if os.path.lexists(target):
            raise FileExistsError(target)
        r_path = os.path.join(bin_dir, "$R" + ident)
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        shutil.move(r_path, target)
        try:
            os.remove(os.path.join(bin_dir, "$I" + ident))
        except OSError:
            pass  # restored content matters; a stray $I is harmless

    # -- internals ----------------------------------------------------------

    def _entries(self) -> Iterable[tuple[str, str, IndexRecord]]:
        for bin_dir in self._bins():
            try:
                names = os.listdir(bin_dir)
            except OSError:
                continue
            for name in names:
                if not name.startswith("$I"):
                    continue
                try:
                    with open(os.path.join(bin_dir, name), "rb") as fh:
                        rec = parse_index_record(fh.read(4096))
                except (OSError, ValueError):
                    continue
                ident = name[2:]
                if os.path.lexists(os.path.join(bin_dir, "$R" + ident)):
                    yield bin_dir, ident, rec

    def _find(self, original: str, since: float) -> Optional[tuple[str, str]]:
        want = ntpath.normcase(ntpath.normpath(original))
        best: Optional[tuple[float, str, str]] = None
        for bin_dir, ident, rec in self._entries():
            if ntpath.normcase(ntpath.normpath(rec.original_path)) != want:
                continue
            if rec.deleted_at < since:
                continue
            if best is None or rec.deleted_at > best[0]:
                best = (rec.deleted_at, bin_dir, ident)
        return (best[1], best[2]) if best else None

    def _locate(self, record: TrashRecord) -> Optional[tuple[str, str]]:
        bin_dir, ident = record.data.get("bin"), record.data.get("id")
        if bin_dir and ident:
            if os.path.lexists(os.path.join(str(bin_dir), "$R" + str(ident))):
                return str(bin_dir), str(ident)
        return self._find(record.original_path, since=record.deleted_at - 5.0)


__all__ = [
    "IndexRecord",
    "WindowsRecycleBin",
    "default_bins",
    "encode_index_record",
    "epoch_to_filetime",
    "filetime_to_epoch",
    "parse_index_record",
]

"""Append-only, hash-chained JSONL audit log.

Every record carries ``seq`` (1, 2, 3...), ``prev`` (the previous record's
hash) and ``hash`` = SHA-256 of ``prev`` + the canonical JSON of the record
without its hash. The chain idea follows the platform's SQLite
``kairo.security.audit.AuditLogger``; this log is JSONL so the desktop app
can stream it and so it rotates by size. A ``.head`` side file holds the
latest ``seq``/``hash`` so truncating the tail is detected too.

Rotation keeps ``backups`` older files (``audit.jsonl.1`` is the newest);
the chain continues across files. When the oldest files have been rotated
away, the first remaining record's ``prev`` is accepted as the anchor.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

logger = logging.getLogger(__name__)

DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_BACKUPS = 5


@dataclass(frozen=True, slots=True)
class ChainStatus:
    """Result of :meth:`AuditLog.verify_chain`."""

    ok: bool
    records: int
    error: str = ""
    file: str = ""
    line: int = 0


def _canonical(record: dict[str, Any]) -> str:
    return json.dumps(
        record, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


def record_hash(prev: str, record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    return hashlib.sha256((prev + _canonical(body)).encode("utf-8")).hexdigest()


class AuditLog:
    """Thread-safe audit log. ``path=None`` keeps records in memory."""

    def __init__(
        self,
        path: str | Path | None,
        *,
        max_bytes: int = DEFAULT_MAX_BYTES,
        backups: int = DEFAULT_BACKUPS,
        clock: Callable[[], float] = time.time,
        fsync: bool = False,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.max_bytes = max(1024, int(max_bytes))
        self.backups = max(0, int(backups))
        self._clock = clock
        self._fsync = fsync
        self._lock = threading.Lock()
        self._memory: list[str] = []
        self._seq = 0
        self._prev = ""
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            last = self._last_record()
            if last is not None:
                self._seq = int(last.get("seq", 0))
                self._prev = str(last.get("hash", ""))

    # -- writing -------------------------------------------------------------
    def append(self, event: str, **fields: Any) -> dict[str, Any]:
        """Append one record and return it (with ``seq``, ``prev``, ``hash``)."""
        with self._lock:
            record: dict[str, Any] = {
                "seq": self._seq + 1,
                "ts": round(float(self._clock()), 6),
                "event": event,
                **fields,
                "prev": self._prev,
            }
            record = json.loads(_canonical(record))  # JSON-safe, stable types
            record["hash"] = record_hash(self._prev, record)
            line = _canonical(record) + "\n"
            if self.path is None:
                self._memory.append(line)
            else:
                self._write(line)
                self._write_head(record["seq"], record["hash"])
            self._seq, self._prev = record["seq"], record["hash"]
            return record

    def _write(self, line: str) -> None:
        assert self.path is not None
        data = line.encode("utf-8")
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            size = 0
        if size and size + len(data) > self.max_bytes:
            self._rotate()
        with open(self.path, "ab") as fh:
            fh.write(data)
            fh.flush()
            if self._fsync:
                os.fsync(fh.fileno())

    def _rotate(self) -> None:
        assert self.path is not None
        if self.backups == 0:
            self.path.unlink(missing_ok=True)
            return
        oldest = self._backup(self.backups)
        oldest.unlink(missing_ok=True)
        for i in range(self.backups - 1, 0, -1):
            src = self._backup(i)
            if src.exists():
                os.replace(src, self._backup(i + 1))
        os.replace(self.path, self._backup(1))

    def _head_path(self) -> Path:
        assert self.path is not None
        return self.path.with_name(self.path.name + ".head")

    def _write_head(self, seq: int, digest: str) -> None:
        head = self._head_path()
        tmp = head.with_name(head.name + ".tmp")
        tmp.write_text(json.dumps({"seq": seq, "hash": digest}), encoding="utf-8")
        os.replace(tmp, head)

    def _backup(self, i: int) -> Path:
        assert self.path is not None
        return self.path.with_name(f"{self.path.name}.{i}")

    # -- reading ---------------------------------------------------------------
    def files(self) -> list[Path]:
        """Log files from oldest to newest."""
        if self.path is None:
            return []
        out = [self._backup(i) for i in range(self.backups, 0, -1)]
        out.append(self.path)
        return [p for p in out if p.exists()]

    def _lines(self) -> Iterator[tuple[str, int, str]]:
        if self.path is None:
            for n, line in enumerate(self._memory, start=1):
                yield "<memory>", n, line
            return
        for p in self.files():
            with open(p, encoding="utf-8", errors="replace") as fh:
                for n, line in enumerate(fh, start=1):
                    yield str(p), n, line

    def records(self) -> list[dict[str, Any]]:
        """All parseable records, oldest first."""
        out = []
        with self._lock:
            for _, _, line in self._lines():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def _last_record(self) -> dict[str, Any] | None:
        for p in reversed(self.files()):
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in reversed(lines):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    continue
        return None

    @property
    def tail_hash(self) -> str:
        return self._prev

    def verify_chain(self) -> ChainStatus:
        """Re-hash every record; report the first broken link."""
        with self._lock:
            return self._verify()

    def _verify(self) -> ChainStatus:
        count = 0
        prev: str | None = None
        seq: int | None = None
        last: dict[str, Any] | None = None
        for name, n, line in self._lines():
            if not line.strip():
                return ChainStatus(False, count, "blank line in log", name, n)
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                return ChainStatus(False, count, "line is not valid JSON", name, n)
            if not isinstance(rec, dict) or "hash" not in rec or "prev" not in rec:
                return ChainStatus(False, count, "record has no hash chain", name, n)
            if prev is None:
                if rec.get("seq") == 1 and rec["prev"] != "":
                    return ChainStatus(
                        False, count, "first record has a prev hash", name, n
                    )
            elif rec["prev"] != prev:
                return ChainStatus(False, count, "prev hash does not match", name, n)
            if seq is not None and rec.get("seq") != seq + 1:
                return ChainStatus(
                    False, count, "sequence gap (records removed)", name, n
                )
            if record_hash(rec["prev"], rec) != rec["hash"]:
                return ChainStatus(False, count, "record was modified", name, n)
            prev, seq, last = rec["hash"], rec.get("seq"), rec
            count += 1
        if self.path is not None:
            head = self._head_path()
            if head.exists():
                try:
                    want = json.loads(head.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    return ChainStatus(
                        False, count, "head file is unreadable", str(head)
                    )
                got = {"seq": last.get("seq"), "hash": last["hash"]} if last else None
                if got != {"seq": want.get("seq"), "hash": want.get("hash")}:
                    return ChainStatus(
                        False,
                        count,
                        "log was truncated (head does not match)",
                        str(head),
                    )
        return ChainStatus(True, count)


__all__ = ["AuditLog", "ChainStatus", "record_hash"]

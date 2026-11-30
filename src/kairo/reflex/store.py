"""Persistent store of learned replays and user-taught shortcuts.

One JSON document, written atomically (temp file + fsync + ``os.replace``).
Every mutation re-reads the file under a cross-process file lock first, so two
Kairo processes (or threads) never lose each other's updates. Reads use an
in-memory copy that is refreshed when the file's mtime changes.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

log = logging.getLogger(__name__)

FORMAT_VERSION = 1


@dataclass(slots=True)
class Entry:
    """One learned replay or named shortcut."""

    key: str  # order-insensitive token key (see matching.phrase_key)
    phrase: str  # normalised phrase it was learned from (or the shortcut name)
    actions: list[dict[str, Any]]  # [{"tool": ..., "args": {...}}]
    reply: str = ""
    kind: str = "learned"  # "learned" | "shortcut"
    template: str = ""  # phrase with the app slot replaced by "{app}"
    app: str = ""  # the app the template's slot stood for
    order: list[str] = field(default_factory=list)  # arg words in phrase order
    created: float = field(default_factory=time.time)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Entry:
        return cls(
            key=str(data["key"]),
            phrase=str(data["phrase"]),
            actions=[
                {"tool": str(a["tool"]), "args": dict(a.get("args") or {})}
                for a in data["actions"]
            ],
            reply=str(data.get("reply", "")),
            kind=str(data.get("kind", "learned")),
            template=str(data.get("template", "")),
            app=str(data.get("app", "")),
            order=[str(w) for w in data.get("order", [])],
            created=float(data.get("created", 0.0)),
        )


def _stamp(stat: os.stat_result) -> tuple[int, int, int]:
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


class ReplayStore:
    """Thread- and process-safe store; ``path=None`` keeps everything in memory."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        if path is not None:
            p = Path(path)
            if p.is_dir() or (not p.suffix and not p.exists()):
                p = p / "reflex.json"
            self.path: Path | None = p
        else:
            self.path = None
        self._lock = threading.RLock()
        self._entries: dict[str, Entry] = {}
        self._stamp: tuple[int, int, int] | None = None
        if self.path is not None:
            self._entries = self._read()

    # -------------------------------------------------------------- reading

    def _read(self) -> dict[str, Entry]:
        assert self.path is not None
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            self._stamp = None
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            entries = {
                e.key: e for e in (Entry.from_dict(d) for d in data.get("entries", []))
            }
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning(
                "reflex store %s is unreadable (%s); starting empty",
                self.path,
                type(exc).__name__,
            )
            entries = {}
        self._stamp = _stamp(stat)
        return entries

    def _refresh(self) -> None:
        if self.path is None:
            return
        try:
            stamp: tuple[int, int, int] | None = _stamp(self.path.stat())
        except FileNotFoundError:
            stamp = None
        if stamp != self._stamp:
            self._entries = self._read()

    def get(self, key: str) -> Entry | None:
        with self._lock:
            self._refresh()
            return self._entries.get(key)

    def entries(self) -> list[Entry]:
        with self._lock:
            self._refresh()
            return list(self._entries.values())

    def __iter__(self) -> Iterator[Entry]:
        return iter(self.entries())

    def __len__(self) -> int:
        return len(self.entries())

    # -------------------------------------------------------------- writing

    def _mutate(self, change: Callable[[dict[str, Entry]], bool]) -> bool:
        with self._lock:
            if self.path is None:
                return change(self._entries)
            from filelock import FileLock  # lazy: only needed when persisting

            self.path.parent.mkdir(parents=True, exist_ok=True)
            with FileLock(str(self.path) + ".lock", timeout=10):
                self._entries = self._read()
                changed = change(self._entries)
                if changed:
                    self._write()
                return changed

    def _write(self) -> None:
        assert self.path is not None
        doc = {
            "version": FORMAT_VERSION,
            "entries": [asdict(e) for e in self._entries.values()],
        }
        fd, tmp = tempfile.mkstemp(
            prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        self._stamp = _stamp(self.path.stat())

    def put(self, entry: Entry) -> bool:
        def change(entries: dict[str, Entry]) -> bool:
            entries[entry.key] = entry
            return True

        return self._mutate(change)

    def remove(self, key: str) -> bool:
        def change(entries: dict[str, Entry]) -> bool:
            return entries.pop(key, None) is not None

        return self._mutate(change)

    def clear(self) -> None:
        def change(entries: dict[str, Entry]) -> bool:
            had = bool(entries)
            entries.clear()
            return had

        self._mutate(change)


__all__ = ["Entry", "FORMAT_VERSION", "ReplayStore"]

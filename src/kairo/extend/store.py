"""On-disk layout, per-extension locks and ``extension.json`` records.

Layout under the Kairo data dir (``kairo.core.paths.get_data_dir()``)::

    extensions/<name>/extension.json   record of one install
    extensions/<name>/src/             the repository snapshot
    extensions/<name>/venv/            private Python environment (if any)
    extensions/.locks/<name>.lock      one install/remove at a time per name
    extensions/.logs/<name>-<ts>.log   redacted install logs (kept on failure)
    extensions/mcp_servers.json        MCP servers Kairo registered (if it owns
                                       the platform's ``[tools.mcp] servers``)
    cache/extend/<host>/<owner>/<repo>/<sha>/   fetched snapshots (for undo)
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

import tomllib

SCHEMA = 1


@dataclass(frozen=True, slots=True)
class ExtendPaths:
    root: Path

    @property
    def extensions(self) -> Path:
        return self.root / "extensions"

    @property
    def cache(self) -> Path:
        return self.root / "cache" / "extend"

    @property
    def locks(self) -> Path:
        return self.extensions / ".locks"

    @property
    def logs(self) -> Path:
        return self.extensions / ".logs"

    @property
    def trash(self) -> Path:
        return self.extensions / ".trash"

    @property
    def config_toml(self) -> Path:
        return self.root / "config.toml"

    @property
    def mcp_file(self) -> Path:
        return self.extensions / "mcp_servers.json"

    def ext_dir(self, name: str) -> Path:
        return self.extensions / name

    def skills_root(self) -> Path:
        """Platform user-skills dir: ``[skills] skills_dir`` or ``<root>/skills``."""
        try:
            with open(self.config_toml, "rb") as fh:
                data = tomllib.load(fh)
            configured = (data.get("skills") or {}).get("skills_dir")
            if isinstance(configured, str) and configured.strip():
                return Path(configured).expanduser()
        except (OSError, tomllib.TOMLDecodeError):
            pass
        return self.root / "skills"


class LockBusy(RuntimeError):
    """Another install/remove of the same extension is in progress."""


_thread_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


@contextmanager
def extension_lock(
    paths: ExtendPaths, name: str, timeout: float = 600.0
) -> Iterator[None]:
    """Exclusive per-extension lock across threads and processes."""
    paths.locks.mkdir(parents=True, exist_ok=True)
    with _guard:
        tlock = _thread_locks.setdefault(str(paths.locks / name), threading.Lock())
    if not tlock.acquire(timeout=max(timeout, 0.0)):
        raise LockBusy(f"{name} is already being installed or removed")
    try:
        fh = open(paths.locks / f"{name}.lock", "a+b")
        try:
            _acquire_file(fh, timeout, name)
            try:
                yield
            finally:
                _release_file(fh)
        finally:
            fh.close()
    finally:
        tlock.release()


def _acquire_file(fh: Any, timeout: float, name: str) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise LockBusy(
                    f"{name} is already being installed or removed"
                ) from None
            time.sleep(0.05)


def _release_file(fh: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def read_record(paths: ExtendPaths, name: str) -> dict[str, Any] | None:
    path = paths.ext_dir(name) / "extension.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("name") == name else None


def list_records(paths: ExtendPaths) -> list[dict[str, Any]]:
    if not paths.extensions.is_dir():
        return []
    out = []
    for child in sorted(paths.extensions.iterdir()):
        if child.is_dir() and not child.name.startswith("."):
            rec = read_record(paths, child.name)
            if rec is not None:
                out.append(rec)
    return out


__all__ = [
    "ExtendPaths",
    "LockBusy",
    "SCHEMA",
    "extension_lock",
    "list_records",
    "read_record",
    "write_json_atomic",
]

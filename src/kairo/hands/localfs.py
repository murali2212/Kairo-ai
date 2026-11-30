"""The real local file system behind the ``FileSystem`` protocol.

OS-neutral (it is used by the Windows backend and unit-tested on Linux). The
Recycle Bin and the search index are injected: on Windows they are
:class:`kairo.hands.recyclebin.WindowsRecycleBin` and the Windows Search
indexer.
"""

from __future__ import annotations

import os
import shutil
import stat as stat_mod
import tempfile
from typing import Callable, Mapping, Optional, Protocol

from kairo.hands.api import DirEntry, ErrorCode, FileStat, HandsError, TrashRecord

IndexSearch = Callable[[str, str, bool, int], Optional[list[str]]]

_KNOWN_SUBFOLDERS = {
    "desktop": "Desktop",
    "documents": "Documents",
    "downloads": "Downloads",
    "pictures": "Pictures",
    "music": "Music",
    "videos": "Videos",
    "screenshots": os.path.join("Pictures", "Screenshots"),
}


class RecycleBin(Protocol):
    def trash(self, path: str) -> TrashRecord: ...

    def restore(self, record: TrashRecord) -> None: ...


def _is_link(path: str, st: os.stat_result) -> bool:
    if stat_mod.S_ISLNK(st.st_mode):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction and isjunction(path))


class LocalFileSystem:
    """``FileSystem`` over ``os``/``shutil`` with no-overwrite semantics."""

    def __init__(
        self,
        *,
        recycle_bin: Optional[RecycleBin] = None,
        index_search: Optional[IndexSearch] = None,
        home: Optional[str] = None,
        known_folders: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.flavor = "windows" if os.name == "nt" else "posix"
        self._recycle = recycle_bin
        self._index = index_search
        self._home = home or os.path.expanduser("~")
        if known_folders is None:
            known_folders = {
                k: os.path.join(self._home, v) for k, v in _KNOWN_SUBFOLDERS.items()
            }
        self._known = dict(known_folders)

    def home(self) -> str:
        return self._home

    def known_folders(self) -> dict[str, str]:
        return {**self._known, "home": self._home}

    def stat(self, path: str) -> Optional[FileStat]:
        try:
            st = os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return None
        link = _is_link(path, st)
        is_dir = os.path.isdir(path) if link else stat_mod.S_ISDIR(st.st_mode)
        return FileStat(path, is_dir, link, st.st_size, st.st_mtime)

    def scandir(self, path: str) -> list[DirEntry]:
        out = []
        with os.scandir(path) as it:
            for e in it:
                junction = getattr(e, "is_junction", lambda: False)()
                try:
                    is_dir = e.is_dir()
                except OSError:
                    is_dir = False
                out.append(DirEntry(e.name, e.path, is_dir, e.is_symlink() or junction))
        out.sort(key=lambda d: d.name.lower())
        return out

    def realpath(self, path: str) -> str:
        return os.path.realpath(path)

    def read_bytes(self, path: str, limit: int = -1) -> bytes:
        with open(path, "rb") as fh:
            return fh.read() if limit < 0 else fh.read(limit)

    def write_bytes(self, path: str, data: bytes) -> None:
        """Atomic replace: write a temp file next to ``path``, then rename."""
        directory = os.path.dirname(path) or "."
        if os.path.isdir(path):
            raise IsADirectoryError(path)
        fd, tmp = tempfile.mkstemp(prefix=".kairo-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def mkdirs(self, path: str) -> None:
        os.makedirs(path, exist_ok=True)

    def rename(self, src: str, dst: str) -> None:
        if not os.path.lexists(src):
            raise FileNotFoundError(src)
        same = os.path.normcase(os.path.abspath(src)) == os.path.normcase(
            os.path.abspath(dst)
        )
        if os.path.lexists(dst) and not same:
            raise FileExistsError(dst)
        try:
            os.rename(src, dst)
        except OSError as exc:
            if getattr(exc, "errno", None) != 18 and not isinstance(
                exc, PermissionError
            ):
                raise
            # EXDEV (or a cross-volume refusal): copy then delete, links kept.
            shutil.move(src, dst)

    def copy_file(self, src: str, dst: str) -> None:
        with open(src, "rb") as fin, open(dst, "xb") as fout:
            shutil.copyfileobj(fin, fout, 1024 * 1024)
        shutil.copystat(src, dst)

    def remove_file(self, path: str) -> None:
        if os.path.isdir(path) and not os.path.islink(path):
            raise IsADirectoryError(path)
        os.remove(path)

    def trash(self, path: str) -> TrashRecord:
        if self._recycle is None:
            raise HandsError(ErrorCode.UNAVAILABLE, "No Recycle Bin is available.")
        if not os.path.lexists(path):
            raise FileNotFoundError(path)
        return self._recycle.trash(path)

    def restore(self, record: TrashRecord) -> None:
        if self._recycle is None:
            raise HandsError(ErrorCode.UNAVAILABLE, "No Recycle Bin is available.")
        self._recycle.restore(record)

    def index_search(
        self, query: str, folder: str, *, content: bool, limit: int
    ) -> Optional[list[str]]:
        if self._index is None:
            return None
        return self._index(query, folder, content, limit)


__all__ = ["LocalFileSystem", "RecycleBin"]

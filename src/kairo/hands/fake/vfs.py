"""In-memory Windows-style file system with a Recycle Bin (implements ``FileSystem``).

Paths use Windows syntax (``C:\\Users\\Owner\\Downloads\\a.txt``), names are
case-insensitive and case-preserving, and the primitives raise the same
``OSError`` subclasses a real NTFS volume would, so providers behave the same
against the simulator and the real machine.
"""

from __future__ import annotations

import ntpath
from dataclasses import dataclass, field
from typing import Callable, Optional, Union

from kairo.hands.api import DirEntry, FileStat, TrashRecord


@dataclass
class _File:
    name: str
    data: bytes = b""
    mtime: float = 0.0


@dataclass
class _Link:
    name: str
    target: str
    mtime: float = 0.0


@dataclass
class _Dir:
    name: str
    children: dict[str, Union[_File, _Dir, _Link]] = field(default_factory=dict)
    mtime: float = 0.0


Node = Union[_File, _Dir, _Link]


@dataclass
class _Binned:
    id: int
    original_path: str
    deleted_at: float
    node: Node


class VirtualFS:
    """A small NTFS-like tree. ``clock`` supplies mtimes and deletion times."""

    flavor = "windows"

    def __init__(
        self,
        home: str = "C:\\Users\\Owner",
        *,
        clock: Callable[[], float] = lambda: 1_767_600_000.0,
        indexed: bool = True,
    ) -> None:
        self._clock = clock
        self._drives: dict[str, _Dir] = {"c:": _Dir("C:")}
        self._home = home
        self.indexed = indexed
        self.read_only: set[str] = set()  # lower-case paths refusing writes
        self.recycle_bin: list[_Binned] = []
        self.opened: list[str] = []
        self._next_bin_id = 1
        self._known = {
            "desktop": "Desktop",
            "documents": "Documents",
            "downloads": "Downloads",
            "pictures": "Pictures",
            "music": "Music",
            "videos": "Videos",
            "screenshots": "Pictures\\Screenshots",
        }
        for sub in self._known.values():
            self.mkdirs(ntpath.join(home, sub))

    # -- FileSystem protocol ---------------------------------------------------

    def home(self) -> str:
        return self._home

    def known_folders(self) -> dict[str, str]:
        out = {k: ntpath.join(self._home, v) for k, v in self._known.items()}
        out["home"] = self._home
        return out

    def stat(self, path: str) -> Optional[FileStat]:
        node = self._lookup(path, follow_last=False)
        if node is None:
            return None
        if isinstance(node, _Link):
            target = self._lookup(node.target, follow_last=True)
            return FileStat(
                self._norm(path), isinstance(target, _Dir), True, 0, node.mtime
            )
        size = len(node.data) if isinstance(node, _File) else 0
        return FileStat(
            self._norm(path), isinstance(node, _Dir), False, size, node.mtime
        )

    def scandir(self, path: str) -> list[DirEntry]:
        node = self._lookup(path, follow_last=True)
        if node is None:
            raise FileNotFoundError(path)
        if not isinstance(node, _Dir):
            raise NotADirectoryError(path)
        base = self._norm(path)
        out = []
        for child in sorted(node.children.values(), key=lambda c: c.name.lower()):
            child_path = ntpath.join(base, child.name)
            if isinstance(child, _Link):
                target = self._lookup(child.target, follow_last=True)
                out.append(
                    DirEntry(child.name, child_path, isinstance(target, _Dir), True)
                )
            else:
                out.append(DirEntry(child.name, child_path, isinstance(child, _Dir)))
        return out

    def realpath(self, path: str) -> str:
        drive, parts = self._split(path)
        resolved: list[str] = []
        hops = 0
        queue = list(parts)
        while queue:
            part = queue.pop(0)
            node = self._walk(drive, resolved + [part])
            if isinstance(node, _Link):
                hops += 1
                if hops > 40:
                    raise OSError("too many levels of links")
                drive, target_parts = self._split(node.target)
                resolved, queue = [], target_parts + queue
                continue
            resolved.append(node.name if node is not None else part)
        return self._join(drive, resolved)

    def read_bytes(self, path: str, limit: int = -1) -> bytes:
        node = self._lookup(path, follow_last=True)
        if node is None:
            raise FileNotFoundError(path)
        if isinstance(node, _Dir):
            raise IsADirectoryError(path)
        assert isinstance(node, _File)
        return node.data if limit < 0 else node.data[:limit]

    def write_bytes(self, path: str, data: bytes) -> None:
        self._check_writable(path)
        parent, name = self._parent(path)
        existing = parent.children.get(name.lower())
        if isinstance(existing, _Dir):
            raise IsADirectoryError(path)
        keep = existing.name if existing is not None else name
        parent.children[name.lower()] = _File(keep, bytes(data), self._clock())
        parent.mtime = self._clock()

    def mkdirs(self, path: str) -> None:
        drive, parts = self._split(path)
        node = self._drives.setdefault(drive, _Dir(drive.upper()))
        for part in parts:
            child = node.children.get(part.lower())
            if child is None:
                child = _Dir(part, mtime=self._clock())
                node.children[part.lower()] = child
            if isinstance(child, _Link):
                target = self._lookup(child.target, follow_last=True)
                if not isinstance(target, _Dir):
                    raise FileExistsError(path)
                child = target
            if not isinstance(child, _Dir):
                raise FileExistsError(path)
            node = child

    def rename(self, src: str, dst: str) -> None:
        self._check_writable(src)
        self._check_writable(dst)
        s_parent, s_name = self._parent(src)
        node = s_parent.children.get(s_name.lower())
        if node is None:
            raise FileNotFoundError(src)
        if self._lookup(dst, follow_last=False) is not None and (
            self._norm(src).lower() != self._norm(dst).lower()
        ):
            raise FileExistsError(dst)
        if isinstance(node, _Dir) and self._norm(dst).lower().startswith(
            self._norm(src).lower() + "\\"
        ):
            raise OSError(f"cannot move a folder into itself: {dst}")
        d_parent, d_name = self._parent(dst)
        del s_parent.children[s_name.lower()]
        node.name = d_name
        d_parent.children[d_name.lower()] = node

    def copy_file(self, src: str, dst: str) -> None:
        data = self.read_bytes(src)
        if self._lookup(dst, follow_last=False) is not None:
            raise FileExistsError(dst)
        self.write_bytes(dst, data)

    def remove_file(self, path: str) -> None:
        self._check_writable(path)
        parent, name = self._parent(path)
        node = parent.children.get(name.lower())
        if node is None:
            raise FileNotFoundError(path)
        if isinstance(node, _Dir):
            raise IsADirectoryError(path)
        del parent.children[name.lower()]

    def trash(self, path: str) -> TrashRecord:
        self._check_writable(path)
        parent, name = self._parent(path)
        node = parent.children.get(name.lower())
        if node is None:
            raise FileNotFoundError(path)
        del parent.children[name.lower()]
        item = _Binned(self._next_bin_id, self._norm(path), self._clock(), node)
        self._next_bin_id += 1
        self.recycle_bin.append(item)
        return TrashRecord(
            item.original_path, item.deleted_at, isinstance(node, _Dir), {"id": item.id}
        )

    def restore(self, record: TrashRecord) -> None:
        item = next(
            (b for b in self.recycle_bin if b.id == record.data.get("id")), None
        )
        if item is None:
            raise FileNotFoundError("that item is no longer in the Recycle Bin")
        if self._lookup(item.original_path, follow_last=False) is not None:
            raise FileExistsError(item.original_path)
        self.mkdirs(ntpath.dirname(item.original_path))
        parent, name = self._parent(item.original_path)
        parent.children[name.lower()] = item.node
        self.recycle_bin.remove(item)

    def index_search(
        self, query: str, folder: str, *, content: bool, limit: int
    ) -> Optional[list[str]]:
        if not self.indexed:
            return None
        words = [w.lower() for w in query.split()]
        hits: list[str] = []
        stack = [self._norm(folder)]
        while stack and len(hits) < limit:
            directory = stack.pop()
            try:
                entries = self.scandir(directory)
            except OSError:
                continue
            for entry in entries:
                if entry.is_link:
                    continue  # the indexer does not follow links
                if entry.is_dir:
                    stack.append(entry.path)
                if content:
                    if entry.is_dir:
                        continue
                    text = self.read_bytes(entry.path).decode("utf-8", "replace")
                    if " ".join(words) in " ".join(text.lower().split()):
                        hits.append(entry.path)
                elif all(w in entry.name.lower() for w in words):
                    hits.append(entry.path)
        return hits[:limit]

    # -- simulator helpers ---------------------------------------------------------

    def add_file(self, path: str, text: str | bytes = "") -> str:
        self.mkdirs(ntpath.dirname(self._norm(path)))
        data = text.encode("utf-8") if isinstance(text, str) else text
        self.write_bytes(path, data)
        return self._norm(path)

    def add_link(self, path: str, target: str) -> None:
        parent, name = self._parent(path)
        parent.children[name.lower()] = _Link(name, self._norm(target), self._clock())

    def exists(self, path: str) -> bool:
        return self._lookup(path, follow_last=False) is not None

    def read_text(self, path: str) -> str:
        return self.read_bytes(path).decode("utf-8")

    def listdir(self, path: str) -> list[str]:
        return [e.name for e in self.scandir(path)]

    # -- internals ---------------------------------------------------------------------

    def _norm(self, path: str) -> str:
        drive, parts = self._split(path)
        return self._join(drive, parts)

    @staticmethod
    def _join(drive: str, parts: list[str]) -> str:
        return drive.upper() + "\\" + "\\".join(parts)

    @staticmethod
    def _split(path: str) -> tuple[str, list[str]]:
        norm = ntpath.normpath(path)
        drive, rest = ntpath.splitdrive(norm)
        if not drive or not rest.startswith("\\"):
            raise FileNotFoundError(f"not an absolute path: {path}")
        return drive.lower(), [p for p in rest.split("\\") if p]

    def _walk(self, drive: str, parts: list[str]) -> Optional[Node]:
        node: Optional[Node] = self._drives.get(drive)
        for i, part in enumerate(parts):
            if isinstance(node, _Link):
                node = self._lookup(node.target, follow_last=True)
            if not isinstance(node, _Dir):
                return None
            node = node.children.get(part.lower())
            if node is None:
                return None
            if i < len(parts) - 1 and isinstance(node, _Link):
                node = self._lookup(node.target, follow_last=True)
        return node

    def _lookup(self, path: str, *, follow_last: bool, hops: int = 0) -> Optional[Node]:
        try:
            drive, parts = self._split(path)
        except FileNotFoundError:
            return None
        node = self._walk(drive, parts)
        if follow_last and isinstance(node, _Link):
            if hops > 40:
                raise OSError("too many levels of links")
            return self._lookup(node.target, follow_last=True, hops=hops + 1)
        return node

    def _parent(self, path: str) -> tuple[_Dir, str]:
        drive, parts = self._split(path)
        if not parts:
            raise PermissionError(f"cannot change a drive root: {path}")
        parent = self._lookup(self._join(drive, parts[:-1]), follow_last=True)
        if parent is None:
            raise FileNotFoundError(ntpath.dirname(path))
        if not isinstance(parent, _Dir):
            raise NotADirectoryError(ntpath.dirname(path))
        return parent, parts[-1]

    def _check_writable(self, path: str) -> None:
        norm = self._norm(path).lower()
        for ro in self.read_only:
            if norm == ro or norm.startswith(ro.rstrip("\\") + "\\"):
                raise PermissionError(f"access denied: {path}")


__all__ = ["VirtualFS"]

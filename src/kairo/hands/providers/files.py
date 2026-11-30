"""``files.*``: open, search, move, copy, write and delete (to the Recycle Bin).

Paths go through :mod:`kairo.hands.paths` (``~``, known folders, UNC/device
rejection). Nothing is ever overwritten silently or deleted permanently:
moves and copies refuse an existing destination, writes back up the previous
file for undo, and deletes go to the Recycle Bin.
"""

from __future__ import annotations

import hashlib
import ntpath
import posixpath
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from kairo.assistant.contracts import ActionResult
from kairo.hands.api import DirEntry, ErrorCode, FileStat, HandsError, TrashRecord
from kairo.hands.paths import (
    is_within,
    known_folder,
    reject,
    resolve_user_path,
    safe_walk,
)
from kairo.hands.providers.base import (
    Provider,
    arg_bool,
    arg_list,
    arg_number,
    arg_str,
    arg_text,
    bad,
    fail,
    human_list,
    ok,
    tool,
    undoer,
)

MAX_WRITE_BYTES = 5 * 1024 * 1024
MAX_DELETE = 200
SEARCH_DEADLINE_S = 3.0
CONTENT_SCAN_BYTES = 1024 * 1024
TEXT_EXTS = frozenset(
    ".txt .md .csv .json .log .py .js .ts .html .htm .xml .yaml .yml .ini .cfg "
    ".toml .ps1 .bat .c .cpp .h .cs .java .rs .go .sql .rtf".split()
)
_SKIP_DIRS = frozenset({"appdata", "node_modules", "__pycache__", ".git"})


@contextmanager
def os_errors(path: str) -> Iterator[None]:
    """Translate OSError subclasses into user-facing HandsErrors."""
    name = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or path
    try:
        yield
    except FileNotFoundError:
        raise HandsError(ErrorCode.NOT_FOUND, f"I can't find {name}.") from None
    except FileExistsError:
        raise HandsError(ErrorCode.EXISTS, f"{name} already exists.") from None
    except PermissionError:
        raise HandsError(
            ErrorCode.PERMISSION_DENIED, f"Windows won't let me change {name}."
        ) from None
    except (IsADirectoryError, NotADirectoryError):
        raise HandsError(ErrorCode.BAD_ARGS, f"{name} isn't the right kind.") from None
    except OSError as exc:
        raise HandsError(
            ErrorCode.FAILED, f"That didn't work for {name}.", detail=str(exc)
        ) from None


def _skip_dir(entry: DirEntry) -> bool:
    return entry.name.startswith((".", "$")) or entry.name.lower() in _SKIP_DIRS


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FilesProvider(Provider):
    group = "files"

    @property
    def fs(self):  # type: ignore[no-untyped-def]
        return self.ctx.backend.fs

    @property
    def _p(self):  # type: ignore[no-untyped-def]
        return ntpath if self.fs.flavor == "windows" else posixpath

    def _name(self, path: str) -> str:
        return self._p.basename(path.rstrip("\\/")) or path

    async def _resolve(self, raw: str, base: Optional[str] = None) -> str:
        home = await self.ctx.call(self.fs.home)
        known = await self.ctx.call(self.fs.known_folders)
        return resolve_user_path(
            raw, home=home, known_folders=known, flavor=self.fs.flavor, base=base
        )

    async def _stat(self, path: str) -> Optional[FileStat]:
        return await self.ctx.call(self.fs.stat, path)

    async def _existing(self, raw: str) -> tuple[str, FileStat]:
        path = await self._resolve(raw)
        st = await self._stat(path)
        if st is None:
            raise HandsError(ErrorCode.NOT_FOUND, f"I can't find {self._name(path)}.")
        return path, st

    async def _destination(self, src: str, raw_dest: str) -> str:
        dest = await self._resolve(raw_dest)
        st = await self._stat(dest)
        if st is not None and st.is_dir:
            dest = self._p.join(dest, self._name(src))
        if await self._stat(dest) is not None:
            raise HandsError(
                ErrorCode.EXISTS, f"{self._name(dest)} already exists there."
            )
        parent = self._p.dirname(dest)
        pst = await self._stat(parent)
        if pst is None or not pst.is_dir:
            raise HandsError(
                ErrorCode.NOT_FOUND, f"The folder {self._name(parent)} doesn't exist."
            )
        if is_within(dest, src, self.fs.flavor):
            raise bad("I can't put a folder inside itself.")
        return dest

    # -- open ----------------------------------------------------------------

    @tool("files.open_folder")
    async def open_folder(self, args: dict[str, Any]) -> ActionResult:
        raw = arg_str(args, "name")
        known = await self.ctx.call(self.fs.known_folders)
        home = await self.ctx.call(self.fs.home)
        path = known_folder(raw, known, home) or await self._resolve(raw)
        st = await self._stat(path)
        if st is None:
            raise HandsError(ErrorCode.NOT_FOUND, f"I can't find the folder {raw}.")
        if not st.is_dir:
            raise bad(f"{self._name(path)} is a file, not a folder.")
        with os_errors(path):
            await self.ctx.call(self.ctx.backend.launcher.open_folder, path)
        return ok(f"Opened {self._name(path)}.", output={"path": path})

    @tool("files.open")
    async def open(self, args: dict[str, Any]) -> ActionResult:
        path, st = await self._existing(arg_str(args, "path"))
        launcher = self.ctx.backend.launcher
        with os_errors(path):
            if st.is_dir:
                await self.ctx.call(launcher.open_folder, path)
            else:
                await self.ctx.call(launcher.open_path, path)
        return ok(f"Opened {self._name(path)}.", output={"path": path})

    # -- search ----------------------------------------------------------------

    @tool("files.search")
    async def search(self, args: dict[str, Any]) -> ActionResult:
        query = arg_str(args, "query")
        content = bool(arg_bool(args, "content"))
        if query.lower().startswith("content:"):
            query, content = query[8:].strip(), True
        if not query:
            raise bad("What should I look for?")
        limit = int(arg_number(args, "limit", lo=1, hi=200) or 25)
        raw_folder = arg_str(args, "folder", required=False)
        if raw_folder:
            folder, st = await self._existing(raw_folder)
            if not st.is_dir:
                raise bad(f"{self._name(folder)} isn't a folder.")
        else:
            folder = await self.ctx.call(self.fs.home)
        hits = await self.ctx.call(
            self.fs.index_search, query, folder, content=content, limit=limit
        )
        source = "index"
        if hits is None:
            source = "scan"
            hits = await self.ctx.call(self._scan, query, folder, content, limit)
        rows = [{"path": p, "name": self._name(p)} for p in hits[:limit]]
        kind = "containing" if content else "named"
        if not rows:
            return ok(f"No files {kind} {query!r}.", output=[])
        n = len(rows)
        return ok(
            f"Found {n} file{'s' if n != 1 else ''} {kind} {query!r}; "
            f"the first is {rows[0]['name']}.",
            output={"results": rows, "source": source},
        )

    def _scan(self, query: str, folder: str, content: bool, limit: int) -> list[str]:
        """Fallback name (or small-text-file content) search. Blocking."""
        words = [w.lower() for w in query.split()]
        phrase = " ".join(words)
        hits: list[str] = []
        for entry, _ in safe_walk(
            self.fs, folder, deadline_s=SEARCH_DEADLINE_S, skip_dir=_skip_dir
        ):
            name = entry.name.lower()
            if not content:
                if all(w in name for w in words):
                    hits.append(entry.path)
            elif not entry.is_dir and not entry.is_link:
                if self._p.splitext(name)[1] not in TEXT_EXTS:
                    continue
                try:
                    data = self.fs.read_bytes(entry.path, CONTENT_SCAN_BYTES)
                except OSError:
                    continue
                text = " ".join(data.decode("utf-8", "replace").lower().split())
                if phrase in text:
                    hits.append(entry.path)
            if len(hits) >= limit:
                break
        return hits

    # -- move / copy -------------------------------------------------------------

    @tool("files.move")
    async def move(self, args: dict[str, Any]) -> ActionResult:
        src, _ = await self._existing(arg_str(args, "src"))
        dest = await self._destination(src, arg_str(args, "dest"))
        with os_errors(src):
            await self.ctx.call(self.fs.rename, src, dest)
        verified = await self._stat(dest) is not None and await self._stat(src) is None
        renamed = self._p.dirname(src).lower() == self._p.dirname(dest).lower()
        verb = (
            f"Renamed it to {self._name(dest)}"
            if renamed
            else (f"Moved {self._name(src)} to {self._name(self._p.dirname(dest))}")
        )
        return ok(
            verb + ".",
            output={"src": src, "dest": dest},
            undo=self.token("files.move", {"src": src, "dest": dest}, "move it back"),
            verified=verified,
        )

    @undoer("files.move")
    async def undo_move(self, data: dict[str, Any]) -> ActionResult:
        src, dest = str(data["src"]), str(data["dest"])
        if await self._stat(dest) is None:
            return fail(ErrorCode.STALE, f"{self._name(dest)} isn't there anymore.")
        if await self._stat(src) is not None:
            return fail(ErrorCode.EXISTS, f"Something new is at {self._name(src)} now.")
        with os_errors(dest):
            await self.ctx.call(self.fs.rename, dest, src)
        return ok(
            f"Moved {self._name(src)} back.", verified=await self._stat(src) is not None
        )

    @tool("files.copy")
    async def copy(self, args: dict[str, Any]) -> ActionResult:
        src, st = await self._existing(arg_str(args, "src"))
        dest = await self._destination(src, arg_str(args, "dest"))
        with os_errors(src):
            if st.is_dir:
                copied, skipped = await self.ctx.call(self._copy_tree, src, dest)
            else:
                await self.ctx.call(self.fs.copy_file, src, dest)
                copied, skipped = 1, 0
        dst_st = await self._stat(dest)
        verified = dst_st is not None and (st.is_dir or dst_st.size == st.size)
        msg = f"Copied {self._name(src)} to {self._name(self._p.dirname(dest))}."
        if skipped:
            msg += f" Skipped {skipped} link{'s' if skipped != 1 else ''} outside it."
        undo = self.token(
            "files.copy",
            {"dest": dest, "is_dir": st.is_dir, "size": dst_st.size if dst_st else 0},
            "remove the copy",
        )
        return ok(
            msg,
            output={"src": src, "dest": dest, "files": copied},
            undo=undo,
            verified=verified,
        )

    def _copy_tree(self, src: str, dest: str) -> tuple[int, int]:
        """Copy a folder without following links out of it. Blocking."""
        self.fs.mkdirs(dest)
        copied = skipped = 0
        real_src = self.fs.realpath(src)
        for entry, _ in safe_walk(self.fs, src, max_entries=200_000):
            rel = entry.path[len(src) :].lstrip("\\/")
            target = self._p.join(dest, rel)
            if entry.is_link:
                real = self.fs.realpath(entry.path)
                if not is_within(real, real_src, self.fs.flavor):
                    skipped += 1
                    continue
            if entry.is_dir:
                self.fs.mkdirs(target)
            else:
                self.fs.copy_file(entry.path, target)
                copied += 1
        return copied, skipped

    @undoer("files.copy")
    async def undo_copy(self, data: dict[str, Any]) -> ActionResult:
        dest = str(data["dest"])
        st = await self._stat(dest)
        if st is None:
            return fail(
                ErrorCode.STALE, f"The copy {self._name(dest)} is already gone."
            )
        if not data.get("is_dir") and st.size != int(data.get("size", -1)):
            return fail(
                ErrorCode.STALE, f"{self._name(dest)} changed since, so I left it."
            )
        with os_errors(dest):
            await self.ctx.call(self.fs.trash, dest)
        return ok(
            "Removed the copy (it's in the Recycle Bin).",
            verified=await self._stat(dest) is None,
        )

    # -- write -----------------------------------------------------------------

    @tool("files.write")
    async def write(self, args: dict[str, Any]) -> ActionResult:
        path = await self._resolve(arg_str(args, "path"))
        data = arg_text(args, "text", max_len=MAX_WRITE_BYTES).encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise bad("That text is too big to write (5 MB at most).")
        parent = self._p.dirname(path)
        pst = await self._stat(parent)
        if pst is None or not pst.is_dir:
            raise HandsError(
                ErrorCode.NOT_FOUND, f"The folder {self._name(parent)} doesn't exist."
            )
        st = await self._stat(path)
        if st is not None and st.is_dir:
            raise bad(f"{self._name(path)} is a folder.")
        backup = ""
        if st is not None:
            backup_dir = self._p.join(self.ctx.state_dir, "undo", uuid.uuid4().hex[:12])
            backup = self._p.join(backup_dir, self._name(path))
            with os_errors(path):
                await self.ctx.call(self.fs.mkdirs, backup_dir)
                await self.ctx.call(self.fs.copy_file, path, backup)
        with os_errors(path):
            await self.ctx.call(self.fs.write_bytes, path, data)
            back = await self.ctx.call(self.fs.read_bytes, path)
        verb = "Updated" if st is not None else "Created"
        undo = self.token(
            "files.write",
            {"path": path, "backup": backup, "sha256": _sha(data)},
            "restore the previous file" if backup else "remove the new file",
        )
        return ok(
            f"{verb} {self._name(path)}.",
            output={"path": path, "bytes": len(data)},
            undo=undo,
            verified=back == data,
        )

    @undoer("files.write")
    async def undo_write(self, data: dict[str, Any]) -> ActionResult:
        path, backup = str(data["path"]), str(data.get("backup") or "")
        if await self._stat(path) is None:
            return fail(ErrorCode.STALE, f"{self._name(path)} is gone already.")
        with os_errors(path):
            current = await self.ctx.call(self.fs.read_bytes, path)
        if _sha(current) != data.get("sha256"):
            return fail(
                ErrorCode.STALE, f"{self._name(path)} changed since, so I left it."
            )
        with os_errors(path):
            if not backup:
                await self.ctx.call(self.fs.trash, path)
                return ok(
                    f"Removed {self._name(path)} (it's in the Recycle Bin).",
                    verified=await self._stat(path) is None,
                )
            previous = await self.ctx.call(self.fs.read_bytes, backup)
            await self.ctx.call(self.fs.write_bytes, path, previous)
            await self.ctx.call(self.fs.remove_file, backup)
            back = await self.ctx.call(self.fs.read_bytes, path)
        return ok(
            f"Restored the previous {self._name(path)}.", verified=back == previous
        )

    # -- delete ----------------------------------------------------------------

    @tool("files.delete")
    async def delete(self, args: dict[str, Any]) -> ActionResult:
        raw_paths = arg_list(args, "paths")
        if len(raw_paths) > MAX_DELETE:
            raise bad(f"That's too many files at once ({MAX_DELETE} at most).")
        home = await self.ctx.call(self.fs.home)
        known = (await self.ctx.call(self.fs.known_folders)).values()
        targets: list[str] = []
        for raw in raw_paths:
            path, _ = await self._existing(str(raw))
            protected = [home, *known]
            if self._p.dirname(path) == path or any(
                is_within(p, path, self.fs.flavor) for p in protected
            ):
                raise reject(
                    f"I won't delete {self._name(path)}: it holds your folders."
                )
            targets.append(path)
        records: list[TrashRecord] = []
        problems: list[str] = []
        for path in targets:
            try:
                with os_errors(path):
                    records.append(await self.ctx.call(self.fs.trash, path))
            except HandsError as exc:
                problems.append(exc.message)
        gone = [
            r.original_path
            for r in records
            if await self._stat(r.original_path) is None
        ]
        undo = (
            self.token(
                "files.delete",
                {"records": [r.to_dict() for r in records], "at": time.time()},
                "restore from the Recycle Bin",
            )
            if records
            else None
        )
        names = [self._name(r.original_path) for r in records]
        if not records:
            return fail(ErrorCode.FAILED, " ".join(problems))
        msg = (
            f"Moved {human_list(names)} to the Recycle Bin."
            if len(names) <= 3
            else f"Moved {len(names)} items to the Recycle Bin."
        )
        if problems:
            result = fail(ErrorCode.FAILED, msg + " " + " ".join(problems))
            result.undo, result.verified = undo, False
            return result
        return ok(
            msg,
            output={"deleted": [r.original_path for r in records]},
            undo=undo,
            verified=len(gone) == len(records),
        )

    @undoer("files.delete")
    async def undo_delete(self, data: dict[str, Any]) -> ActionResult:
        records = [TrashRecord.from_dict(r) for r in data.get("records") or []]
        restored, problems = [], []
        for rec in records:
            try:
                with os_errors(rec.original_path):
                    await self.ctx.call(self.fs.restore, rec)
                restored.append(rec.original_path)
            except HandsError as exc:
                problems.append(exc.message)
        if not restored:
            return fail(ErrorCode.STALE, " ".join(problems) or "Nothing to restore.")
        present = [p for p in restored if await self._stat(p) is not None]
        msg = f"Restored {human_list([self._name(p) for p in restored])}."
        if problems:
            msg += " " + " ".join(problems)
        return ok(
            msg, output={"restored": restored}, verified=len(present) == len(records)
        )


__all__ = ["FilesProvider", "os_errors"]

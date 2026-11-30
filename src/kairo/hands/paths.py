"""Path safety helpers for ``files.*``.

Guardian decides *whether* a file action is allowed; this module makes sure
the path a provider acts on means what the user said:

* ``~`` and known folders ("Downloads/report.pdf") resolve to real paths;
  other relative paths resolve against the user's home, never the daemon's
  working directory.
* UNC shares (``\\\\server\\share``), device namespaces (``\\\\.\\``,
  ``\\\\?\\``, ``\\??\\``), reserved DOS device names (``CON``, ``NUL``,
  ``COM1``...), alternate data streams (``a.txt:secret``), wildcards and
  trailing dots/spaces (which Windows silently strips) are rejected.
* Recursive operations walk with :func:`safe_walk`, which never follows a
  symlink or junction to a target outside the root being walked.
"""

from __future__ import annotations

import ntpath
import posixpath
import re
import time
from typing import Callable, Iterator, Mapping, Optional

from kairo.hands.api import DirEntry, ErrorCode, FileSystem, HandsError

_RESERVED = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$", "clock$"}
    | {f"{p}{d}" for p in ("com", "lpt") for d in "0123456789¹²³"}
)
_WIN_BAD_CHARS = re.compile(r'[<>"|?*\x00-\x1f]')
_POSIX_DEVICE_ROOTS = ("/dev", "/proc", "/sys")

KNOWN_FOLDER_ALIASES: dict[str, str] = {
    "home": "home",
    "user": "home",
    "my files": "home",
    "desktop": "desktop",
    "documents": "documents",
    "my documents": "documents",
    "docs": "documents",
    "downloads": "downloads",
    "download": "downloads",
    "pictures": "pictures",
    "photos": "pictures",
    "images": "pictures",
    "music": "music",
    "videos": "videos",
    "movies": "videos",
    "screenshots": "screenshots",
}


def _mod(flavor: str):  # type: ignore[no-untyped-def]
    return ntpath if flavor == "windows" else posixpath


def reject(message: str, detail: str = "") -> HandsError:
    return HandsError(ErrorCode.PATH_REJECTED, message, detail=detail)


def check_path_syntax(path: str, flavor: str = "windows") -> None:
    """Raise ``HandsError(PATH_REJECTED)`` if ``path`` is unsafe or ambiguous."""
    if not path or not path.strip():
        raise reject("That path is empty.")
    if "\x00" in path:
        raise reject("That path contains a null character.")
    if path.startswith(("\\\\", "//", "\\??\\", "/??/")):
        raise reject(
            "Network shares and device paths aren't allowed.", detail=path[:80]
        )
    if flavor != "windows":
        if any(ord(c) < 32 for c in path):
            raise reject("That path contains control characters.")
        norm = posixpath.normpath(path)
        if any(norm == r or norm.startswith(r + "/") for r in _POSIX_DEVICE_ROOTS):
            raise reject("Device and system paths aren't allowed.")
        return
    drive, rest = ntpath.splitdrive(path)
    if drive and not re.fullmatch(r"[A-Za-z]:", drive):
        raise reject("Network shares and device paths aren't allowed.")
    if drive and rest and rest[0] not in "\\/":
        raise reject(f"Use a full path like {drive}\\folder, not {drive}folder.")
    if ":" in rest:
        raise reject("Alternate data streams and device names aren't allowed.")
    if _WIN_BAD_CHARS.search(rest):
        raise reject("That path contains characters Windows doesn't allow.")
    for part in re.split(r"[\\/]+", rest):
        if not part or part in (".", ".."):
            continue
        if part[-1] in ". ":
            raise reject(f"File names can't end with a dot or space: {part!r}.")
        stem = part.split(".", 1)[0].rstrip(" ").lower()
        if stem in _RESERVED:
            raise reject(f"{part!r} is a reserved Windows device name.")


def is_absolute(path: str, flavor: str = "windows") -> bool:
    if flavor == "windows":
        drive, rest = ntpath.splitdrive(path)
        return bool(drive) and rest[:1] in ("\\", "/")
    return path.startswith("/")


def resolve_user_path(
    raw: str,
    *,
    home: str,
    known_folders: Mapping[str, str],
    flavor: str = "windows",
    base: Optional[str] = None,
) -> str:
    """Turn what the user said into a normalized absolute path.

    ``"~/x"`` -> home, ``"Downloads/x"`` -> the Downloads folder, absolute paths
    are normalized, anything else is relative to ``base`` (default: home).
    """
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    check_path_syntax(text, flavor)
    mod = _mod(flavor)
    if text == "~" or text.startswith(("~/", "~\\")):
        text = mod.join(home, text[2:]) if len(text) > 1 else home
    elif not is_absolute(text, flavor):
        if flavor == "windows" and text[:1] in "\\/":
            raise reject("Use a full path with a drive letter, like C:\\folder.")
        parts = re.split(r"[\\/]", text, maxsplit=1)
        head = parts[0]
        tail = parts[1] if len(parts) > 1 else ""
        folder = known_folder(head, known_folders, home)
        if folder is not None:
            text = mod.join(folder, tail) if tail else folder
        else:
            text = mod.join(base or home, text)
    out = mod.normpath(text)
    check_path_syntax(out, flavor)
    return out


def known_folder(
    name: str, known_folders: Mapping[str, str], home: Optional[str] = None
) -> Optional[str]:
    """Path of a known folder by (aliased, case-insensitive) name, else None."""
    key = KNOWN_FOLDER_ALIASES.get(" ".join(name.strip().lower().split()))
    if key is None:
        return None
    if key == "home":
        return home or known_folders.get("home")
    return known_folders.get(key)


def normcase(path: str, flavor: str = "windows") -> str:
    return ntpath.normcase(ntpath.normpath(path)) if flavor == "windows" else path


def is_within(path: str, root: str, flavor: str = "windows") -> bool:
    """True if ``path`` is ``root`` or inside it (case-insensitive on Windows)."""
    mod = _mod(flavor)
    p = normcase(mod.normpath(path), flavor)
    r = normcase(mod.normpath(root), flavor)
    if p == r:
        return True
    sep = "\\" if flavor == "windows" else "/"
    return p.startswith(r.rstrip(sep) + sep)


def safe_walk(
    fs: FileSystem,
    root: str,
    *,
    max_depth: int = 12,
    max_entries: int = 50_000,
    deadline_s: Optional[float] = None,
    skip_dir: Optional[Callable[[DirEntry], bool]] = None,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[tuple[DirEntry, int]]:
    """Yield ``(entry, depth)`` for everything under ``root``, depth first.

    Links (symlinks and junctions) are yielded but only descended into when
    their real target is a directory inside ``root``'s real path and has not
    been visited yet (no escapes, no loops). Unreadable directories are skipped.
    """
    flavor = fs.flavor
    real_root = fs.realpath(root)
    visited = {normcase(real_root, flavor)}
    stack: list[tuple[str, int]] = [(root, 0)]
    seen = 0
    end = None if deadline_s is None else clock() + deadline_s
    while stack:
        directory, depth = stack.pop()
        try:
            entries = fs.scandir(directory)
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if seen > max_entries or (end is not None and clock() > end):
                return
            yield entry, depth
            if not entry.is_dir or depth + 1 > max_depth:
                continue
            if skip_dir is not None and skip_dir(entry):
                continue
            if entry.is_link:
                try:
                    target = fs.realpath(entry.path)
                except OSError:
                    continue
                st = fs.stat(target)
                if st is None or not st.is_dir:
                    continue
                if not is_within(target, real_root, flavor):
                    continue
                key = normcase(target, flavor)
            else:
                key = normcase(entry.path, flavor)
            if key in visited:
                continue
            visited.add(key)
            stack.append((entry.path, depth + 1))


__all__ = [
    "KNOWN_FOLDER_ALIASES",
    "check_path_syntax",
    "is_absolute",
    "is_within",
    "known_folder",
    "normcase",
    "reject",
    "resolve_user_path",
    "safe_walk",
]

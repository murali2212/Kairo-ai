#!/usr/bin/env python3
"""Plan, apply and undo folder clean-ups (never deletes anything).

    python organize.py plan ~/Downloads --by type          # JSON plan, no changes
    python organize.py apply ~/Downloads --by type --journal j.json
    python organize.py undo j.json                          # put everything back
    python organize.py duplicates ~/Downloads               # report only

``apply`` writes a journal of every move so ``undo`` can reverse it exactly.
Hidden files, shortcuts in use (``.lnk``/``desktop.ini``), partial downloads and
anything already inside a category folder are left alone.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence

CATEGORIES: dict[str, tuple[str, ...]] = {
    "Images": (
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
        ".heic",
        ".bmp",
        ".tiff",
        ".svg",
        ".raw",
        ".cr2",
        ".nef",
        ".arw",
    ),
    "Videos": (".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv", ".m4v"),
    "Audio": (".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".wma"),
    "Documents": (".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".epub"),
    "Spreadsheets": (".xls", ".xlsx", ".csv", ".ods", ".tsv"),
    "Presentations": (".ppt", ".pptx", ".odp", ".key"),
    "Archives": (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"),
    "Installers": (".exe", ".msi", ".msix", ".appx", ".dmg", ".pkg", ".deb"),
    "Code": (
        ".py",
        ".js",
        ".ts",
        ".json",
        ".html",
        ".css",
        ".ipynb",
        ".sql",
        ".java",
        ".c",
        ".cpp",
        ".cs",
        ".go",
        ".rs",
        ".sh",
        ".ps1",
    ),
    "Fonts": (".ttf", ".otf", ".woff", ".woff2"),
    "Design": (".psd", ".ai", ".fig", ".xd", ".sketch", ".blend"),
}
SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
SKIP_SUFFIXES = {
    ".lnk",
    ".url",
    ".crdownload",
    ".part",
    ".partial",
    ".tmp",
    ".download",
}
_BY_EXT = {ext: cat for cat, exts in CATEGORIES.items() for ext in exts}


class OrganizeError(RuntimeError):
    """Invalid folder, plan or journal."""


@dataclass
class Move:
    src: str
    dest: str


def category_for(path: Path) -> str:
    return _BY_EXT.get(path.suffix.lower(), "Other")


def _candidates(folder: Path) -> Iterable[Path]:
    for item in sorted(folder.iterdir()):
        if not item.is_file() or item.is_symlink():
            continue
        if item.name.startswith(".") or item.name.lower() in SKIP_NAMES:
            continue
        if item.suffix.lower() in SKIP_SUFFIXES:
            continue
        yield item


def _unique(target: Path, taken: set[Path]) -> Path:
    if not target.exists() and target not in taken:
        return target
    stem, suffix = target.stem, target.suffix
    n = 2
    while True:
        alt = target.with_name(f"{stem} ({n}){suffix}")
        if not alt.exists() and alt not in taken:
            return alt
        n += 1


def plan(
    folder: str | Path, *, by: str = "type", include_other: bool = True
) -> list[Move]:
    """Moves that would tidy the top level of ``folder`` (nothing is changed).

    ``by="type"``: Images/, Documents/, ... ; ``by="date"``: 2026/2026-03/ from
    the file's modified time; ``by="type-date"``: Images/2026-03/.
    """
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise OrganizeError(f"Not a folder: {root}")
    if by not in ("type", "date", "type-date"):
        raise OrganizeError("by must be type, date or type-date")
    moves: list[Move] = []
    taken: set[Path] = set()
    for item in _candidates(root):
        cat = category_for(item)
        if cat == "Other" and not include_other and by == "type":
            continue
        month = datetime.fromtimestamp(item.stat().st_mtime).strftime("%Y-%m")
        if by == "type":
            sub = Path(cat)
        elif by == "date":
            sub = Path(month[:4]) / month
        else:
            sub = Path(cat) / month
        dest = _unique(root / sub / item.name, taken)
        taken.add(dest)
        moves.append(Move(str(item), str(dest)))
    return moves


def apply(moves: Sequence[Move], journal: str | Path) -> int:
    """Perform ``moves`` and write a journal for :func:`undo`. Returns count."""
    journal_path = Path(journal)
    if journal_path.exists():
        raise OrganizeError(f"Journal already exists: {journal_path}")
    done: list[Move] = []
    try:
        for m in moves:
            src, dest = Path(m.src), Path(m.dest)
            if not src.is_file():
                continue  # vanished since planning
            if dest.exists():
                dest = _unique(dest, set())
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dest)
            done.append(Move(str(src), str(dest)))
    finally:
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        journal_path.write_text(
            json.dumps({"version": 1, "moves": [asdict(m) for m in done]}, indent=1),
            encoding="utf-8",
        )
    return len(done)


def undo(journal: str | Path) -> int:
    """Reverse a journal (last move first); removes folders it emptied."""
    data = json.loads(Path(journal).read_text(encoding="utf-8"))
    if data.get("version") != 1:
        raise OrganizeError("Unknown journal format")
    restored = 0
    for entry in reversed(data["moves"]):
        src, dest = Path(entry["src"]), Path(entry["dest"])
        if not dest.is_file() or src.exists():
            continue
        src.parent.mkdir(parents=True, exist_ok=True)
        dest.rename(src)
        restored += 1
        parent = dest.parent
        while parent != src.parent and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    return restored


def duplicates(folder: str | Path, *, recursive: bool = True) -> list[list[str]]:
    """Groups of byte-identical files (size first, then SHA-256). Report only."""
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise OrganizeError(f"Not a folder: {root}")
    files = root.rglob("*") if recursive else root.iterdir()
    by_size: dict[int, list[Path]] = {}
    for f in files:
        if f.is_file() and not f.is_symlink():
            by_size.setdefault(f.stat().st_size, []).append(f)
    groups: list[list[str]] = []
    for size, same in by_size.items():
        if len(same) < 2 or size == 0:
            continue
        by_hash: dict[str, list[str]] = {}
        for f in same:
            h = hashlib.sha256()
            with open(f, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            by_hash.setdefault(h.hexdigest(), []).append(str(f))
        groups.extend(sorted(g) for g in by_hash.values() if len(g) > 1)
    return sorted(groups)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="organize.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "apply"):
        p = sub.add_parser(name)
        p.add_argument("folder")
        p.add_argument("--by", default="type", choices=["type", "date", "type-date"])
        p.add_argument("--skip-other", action="store_true")
        if name == "apply":
            p.add_argument("--journal", required=True)
    sub.add_parser("undo").add_argument("journal")
    sub.add_parser("duplicates").add_argument("folder")
    a = ap.parse_args(argv)
    try:
        if a.cmd in ("plan", "apply"):
            moves = plan(a.folder, by=a.by, include_other=not a.skip_other)
            if a.cmd == "plan":
                summary: dict[str, int] = {}
                for m in moves:
                    key = str(
                        Path(m.dest).parent.relative_to(Path(a.folder).expanduser())
                    )
                    summary[key] = summary.get(key, 0) + 1
                out: object = {"moves": [asdict(m) for m in moves], "summary": summary}
            else:
                out = {"moved": apply(moves, a.journal), "journal": a.journal}
        elif a.cmd == "undo":
            out = {"restored": undo(a.journal)}
        else:
            out = {"duplicate_groups": duplicates(a.folder)}
    except (OrganizeError, OSError, json.JSONDecodeError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

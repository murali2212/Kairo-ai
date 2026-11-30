"""VirtualFS, LocalFileSystem, the Recycle Bin format and safe_walk."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.hands.api import ErrorCode, HandsError, TrashRecord
from kairo.hands.fake.vfs import VirtualFS
from kairo.hands.localfs import LocalFileSystem
from kairo.hands.paths import safe_walk
from kairo.hands.recyclebin import (
    WindowsRecycleBin,
    encode_index_record,
    epoch_to_filetime,
    filetime_to_epoch,
    parse_index_record,
)

H = "C:\\Users\\Owner"

# -- VirtualFS ------------------------------------------------------------------


def test_vfs_known_folders_and_basic_io() -> None:
    fs = VirtualFS()
    known = fs.known_folders()
    assert known["downloads"] == H + "\\Downloads" and known["home"] == H
    p = fs.add_file(H + "\\Downloads\\Report.PDF", "hello")
    assert fs.read_text("c:\\users\\owner\\downloads\\report.pdf") == "hello"
    st_ = fs.stat(p)
    assert st_ is not None and st_.size == 5 and not st_.is_dir
    assert fs.listdir(H + "\\Downloads") == ["Report.PDF"]
    assert fs.read_bytes(p, 2) == b"he"
    assert fs.stat(H + "\\missing") is None


def test_vfs_errors_match_ntfs() -> None:
    fs = VirtualFS()
    fs.add_file(H + "\\a.txt", "a")
    fs.add_file(H + "\\b.txt", "b")
    with pytest.raises(FileExistsError):
        fs.rename(H + "\\a.txt", H + "\\B.TXT")
    with pytest.raises(FileNotFoundError):
        fs.rename(H + "\\nope", H + "\\x")
    with pytest.raises(FileExistsError):
        fs.copy_file(H + "\\a.txt", H + "\\b.txt")
    with pytest.raises(FileNotFoundError):
        fs.write_bytes(H + "\\no\\such\\dir.txt", b"")
    with pytest.raises(IsADirectoryError):
        fs.read_bytes(H + "\\Downloads")
    with pytest.raises(IsADirectoryError):
        fs.write_bytes(H + "\\Downloads", b"")
    with pytest.raises(NotADirectoryError):
        fs.scandir(H + "\\a.txt")
    with pytest.raises(FileNotFoundError):
        fs.scandir(H + "\\nope")
    with pytest.raises(OSError):
        fs.rename(H + "\\Documents", H + "\\Documents\\inner")
    with pytest.raises(PermissionError):
        fs.trash("C:\\")
    with pytest.raises(IsADirectoryError):
        fs.remove_file(H + "\\Documents")
    fs.read_only.add((H + "\\Documents").lower())
    with pytest.raises(PermissionError):
        fs.write_bytes(H + "\\Documents\\x.txt", b"")
    with pytest.raises(FileExistsError):
        fs.mkdirs(H + "\\a.txt\\sub")


def test_vfs_rename_case_only_and_move_dir() -> None:
    fs = VirtualFS()
    fs.add_file(H + "\\Documents\\proj\\x.txt", "x")
    fs.rename(H + "\\Documents\\proj", H + "\\Documents\\Proj")
    assert fs.listdir(H + "\\Documents") == ["Proj"]
    fs.rename(H + "\\Documents\\Proj", H + "\\Desktop\\Proj2")
    assert fs.read_text(H + "\\Desktop\\Proj2\\x.txt") == "x"


def test_vfs_trash_and_restore_recreates_parents() -> None:
    fs = VirtualFS()
    fs.add_file(H + "\\Documents\\deep\\f.txt", "data")
    rec = fs.trash(H + "\\Documents\\deep")
    assert rec.is_dir and not fs.exists(H + "\\Documents\\deep")
    assert len(fs.recycle_bin) == 1
    fs.add_file(H + "\\Documents\\deep", "squatter")
    with pytest.raises(FileExistsError):
        fs.restore(rec)
    fs.remove_file(H + "\\Documents\\deep")
    fs.restore(rec)
    assert fs.read_text(H + "\\Documents\\deep\\f.txt") == "data"
    with pytest.raises(FileNotFoundError):
        fs.restore(rec)


def test_vfs_links_and_realpath() -> None:
    fs = VirtualFS()
    fs.add_file("C:\\Data\\secret.txt", "s")
    fs.add_link(H + "\\Documents\\out", "C:\\Data")
    fs.add_link(H + "\\Documents\\loop", H + "\\Documents")
    assert fs.realpath(H + "\\Documents\\out\\secret.txt") == "C:\\Data\\secret.txt"
    st_ = fs.stat(H + "\\Documents\\out")
    assert st_ is not None and st_.is_link and st_.is_dir
    assert fs.read_text(H + "\\Documents\\out\\secret.txt") == "s"
    entries = {e.name: e for e in fs.scandir(H + "\\Documents")}
    assert entries["out"].is_link and entries["out"].is_dir
    names = [e.name for e, _ in safe_walk(fs, H)]
    assert "out" in names and "secret.txt" not in names  # link escapes the root
    assert names.count("loop") == 1  # loop is not followed forever


def test_vfs_index_search() -> None:
    fs = VirtualFS()
    fs.add_file(H + "\\Documents\\Tax Return 2024.pdf", "refund details")
    fs.add_file(H + "\\Documents\\notes.txt", "Remember the TAX   deadline")
    hits = fs.index_search("tax 2024", H, content=False, limit=10)
    assert hits == [H + "\\Documents\\Tax Return 2024.pdf"]
    assert fs.index_search("tax deadline", H, content=True, limit=10) == [
        H + "\\Documents\\notes.txt"
    ]
    fs.indexed = False
    assert fs.index_search("tax", H, content=False, limit=10) is None


# -- Recycle Bin format -------------------------------------------------------------


def test_filetime_round_trip() -> None:
    assert filetime_to_epoch(116_444_736_000_000_000) == 0.0
    assert filetime_to_epoch(epoch_to_filetime(1_700_000_000.5)) == 1_700_000_000.5


def test_parse_v1_and_v2_records() -> None:
    path = "C:\\Users\\Owner\\Desktop\\ünïcode file.txt"
    rec = parse_index_record(encode_index_record(path, 42, 1_700_000_000.0))
    assert (rec.version, rec.size, rec.original_path) == (2, 42, path)
    assert rec.deleted_at == pytest.approx(1_700_000_000.0)
    raw = path.encode("utf-16-le").ljust(520, b"\x00")
    v1 = struct.pack("<qqq", 1, 7, epoch_to_filetime(5.0)) + raw
    rec1 = parse_index_record(v1)
    assert (rec1.version, rec1.original_path, rec1.deleted_at) == (1, path, 5.0)


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"\x00" * 10,
        struct.pack("<qqq", 3, 0, 0) + b"x" * 40,
        struct.pack("<qqq", 2, 0, 0),
        struct.pack("<qqqi", 2, 0, 0, 999) + b"a\x00",
        struct.pack("<qqqi", 2, 0, 0, 1) + b"\x00\x00",
    ],
)
def test_parse_rejects_malformed(bad: bytes) -> None:
    with pytest.raises(ValueError):
        parse_index_record(bad)


@given(st.text(min_size=1, max_size=200).filter(lambda s: "\x00" not in s))
def test_index_record_round_trip(path: str) -> None:
    assert parse_index_record(encode_index_record(path, 0, 0.0)).original_path == path


def _fake_bin(bin_dir: Path, clock: list[float]):  # type: ignore[no-untyped-def]
    counter = [0]

    def trasher(path: str) -> None:
        counter[0] += 1
        ident = f"ABC{counter[0]:03d}" + os.path.splitext(path)[1]
        size = os.path.getsize(path) if os.path.isfile(path) else 0
        (bin_dir / f"$I{ident}").write_bytes(encode_index_record(path, size, clock[0]))
        os.rename(path, bin_dir / f"$R{ident}")

    return trasher


def test_windows_recycle_bin_round_trip(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    clock = [1_700_000_000.0]
    rb = WindowsRecycleBin(
        bins=lambda: [str(bin_dir)],
        trasher=_fake_bin(bin_dir, clock),
        clock=lambda: clock[0],
    )
    victim = tmp_path / "docs" / "a.txt"
    victim.parent.mkdir()
    victim.write_text("keep me")
    rec = rb.trash(str(victim))
    assert not victim.exists() and rec.data["id"] == "ABC001.txt"
    # stale bin data: the restore still finds the item by original path
    rb.restore(TrashRecord(rec.original_path, rec.deleted_at, False, {}))
    assert victim.read_text() == "keep me"
    assert list(bin_dir.iterdir()) == []


def test_windows_recycle_bin_restore_conflicts(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    clock = [100.0]
    rb = WindowsRecycleBin(
        bins=lambda: [str(bin_dir), str(tmp_path / "missing")],
        trasher=_fake_bin(bin_dir, clock),
        clock=lambda: clock[0],
    )
    folder = tmp_path / "dir"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "f.txt").write_text("x")
    (bin_dir / "$Ijunk").write_bytes(b"garbage")
    rec = rb.trash(str(folder))
    assert rec.is_dir
    folder.mkdir()
    with pytest.raises(FileExistsError):
        rb.restore(rec)
    folder.rmdir()
    rb.restore(rec)
    assert (folder / "sub" / "f.txt").read_text() == "x"
    with pytest.raises(FileNotFoundError):
        rb.restore(rec)


def test_windows_recycle_bin_detects_failed_trash(tmp_path: Path) -> None:
    f = tmp_path / "x.txt"
    f.write_text("x")
    rb = WindowsRecycleBin(bins=lambda: [], trasher=lambda p: None)
    with pytest.raises(HandsError) as info:
        rb.trash(str(f))
    assert info.value.code is ErrorCode.FAILED


# -- LocalFileSystem --------------------------------------------------------------


def test_localfs_semantics(tmp_path: Path) -> None:
    fs = LocalFileSystem(home=str(tmp_path))
    assert fs.known_folders()["downloads"] == str(tmp_path / "Downloads")
    a = str(tmp_path / "a.txt")
    fs.write_bytes(a, b"one")
    fs.write_bytes(a, b"two")  # atomic overwrite
    assert fs.read_bytes(a) == b"two" and fs.read_bytes(a, 1) == b"t"
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"]  # no temp left
    b = str(tmp_path / "b.txt")
    fs.copy_file(a, b)
    with pytest.raises(FileExistsError):
        fs.copy_file(a, b)
    with pytest.raises(FileExistsError):
        fs.rename(a, b)
    fs.rename(a, str(tmp_path / "c.txt"))
    assert fs.stat(a) is None and fs.stat(str(tmp_path / "c.txt")) is not None
    with pytest.raises(FileNotFoundError):
        fs.rename(a, b)
    fs.mkdirs(str(tmp_path / "d" / "e"))
    with pytest.raises(IsADirectoryError):
        fs.remove_file(str(tmp_path / "d"))
    with pytest.raises(IsADirectoryError):
        fs.write_bytes(str(tmp_path / "d"), b"")
    fs.remove_file(b)
    assert fs.index_search("x", str(tmp_path), content=False, limit=5) is None
    with pytest.raises(HandsError):
        fs.trash(str(tmp_path / "c.txt"))
    with pytest.raises(HandsError):
        fs.restore(TrashRecord("x", 0.0))


def test_localfs_trash_and_index_delegation(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    clock = [1.0]
    rb = WindowsRecycleBin(
        bins=lambda: [str(bin_dir)],
        trasher=_fake_bin(bin_dir, clock),
        clock=lambda: clock[0],
    )
    calls: list[tuple] = []
    fs = LocalFileSystem(
        home=str(tmp_path),
        recycle_bin=rb,
        index_search=lambda *a: calls.append(a) or ["hit"],
    )
    f = tmp_path / "f.txt"
    f.write_text("x")
    rec = fs.trash(str(f))
    with pytest.raises(FileNotFoundError):
        fs.trash(str(f))
    fs.restore(rec)
    assert f.read_text() == "x"
    assert fs.index_search("q", "/x", content=True, limit=3) == ["hit"]
    assert calls == [("q", "/x", True, 3)]


def test_localfs_safe_walk_does_not_escape_via_symlink(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    (root / "inner").mkdir(parents=True)
    outside.mkdir()
    (outside / "secret.txt").write_text("s")
    (root / "inner" / "ok.txt").write_text("ok")
    os.symlink(outside, root / "escape")
    os.symlink(root / "inner", root / "alias")  # inside: followed once
    os.symlink(root, root / "inner" / "loop")
    fs = LocalFileSystem(home=str(tmp_path))
    walked = [(e.name, d) for e, d in safe_walk(fs, str(root))]
    names = [n for n, _ in walked]
    assert "secret.txt" not in names
    assert names.count("ok.txt") == 1  # inner reached once (via dir or alias)
    entries = {e.name: e for e in fs.scandir(str(root))}
    assert entries["escape"].is_link and entries["escape"].is_dir
    st_ = fs.stat(str(root / "escape"))
    assert st_ is not None and st_.is_link
    assert fs.realpath(str(root / "escape")) == str(outside)


def test_safe_walk_limits(tmp_path: Path) -> None:
    for i in range(5):
        (tmp_path / f"d{i}" / "x" / "y").mkdir(parents=True)
    fs = LocalFileSystem(home=str(tmp_path))
    assert len(list(safe_walk(fs, str(tmp_path), max_entries=3))) == 3
    depths = {d for _, d in safe_walk(fs, str(tmp_path), max_depth=1)}
    assert depths == {0, 1}
    skipped = list(
        safe_walk(fs, str(tmp_path), skip_dir=lambda e: e.name.startswith("d"))
    )
    assert {e.name for e, _ in skipped} == {f"d{i}" for i in range(5)}
    t = [0.0]

    def clock() -> float:
        t[0] += 1.0
        return t[0]

    assert len(list(safe_walk(fs, str(tmp_path), deadline_s=2.5, clock=clock))) <= 2
    assert list(safe_walk(fs, str(tmp_path / "missing"))) == []

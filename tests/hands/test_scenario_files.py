"""Scenarios on the simulated desktop: files.*"""

from __future__ import annotations

import pytest

from kairo.hands.fake import FakeDesktop

from .conftest import Hands

pytestmark = pytest.mark.asyncio
H = "C:\\Users\\Owner"
DL = H + "\\Downloads"
DOCS = H + "\\Documents"


async def test_delete_then_undo_restores_file(hands: Hands, desk: FakeDesktop) -> None:
    path = desk.fs.add_file(DL + "\\report.pdf", "quarterly")
    res = await hands.run("files.delete", paths=["Downloads/report.pdf"])
    assert res.ok and res.verified
    assert res.message == "Moved report.pdf to the Recycle Bin."
    assert not desk.fs.exists(path) and len(desk.fs.recycle_bin) == 1
    undo = await hands.undo(res)
    assert undo.ok and undo.verified and undo.message == "Restored report.pdf."
    assert desk.fs.read_text(path) == "quarterly" and desk.fs.recycle_bin == []


async def test_delete_many_and_partial_restore(hands: Hands, desk: FakeDesktop) -> None:
    paths = [desk.fs.add_file(f"{DL}\\f{i}.txt", str(i)) for i in range(5)]
    res = await hands.run("files.delete", paths=paths)
    assert res.ok and res.message == "Moved 5 items to the Recycle Bin."
    desk.fs.add_file(paths[0], "new")  # something took the old name
    undo = await hands.undo(res)
    assert undo.ok and undo.verified is False and "already exists" in undo.message
    assert desk.fs.read_text(paths[0]) == "new"
    assert all(desk.fs.read_text(p) == str(i) for i, p in enumerate(paths) if i)


async def test_delete_guards(hands: Hands, desk: FakeDesktop) -> None:
    for target in (H, "Downloads", "C:\\", "C:\\Users"):
        res = await hands.run("files.delete", paths=[target])
        assert res.error == "path_rejected", target
    assert (await hands.run("files.delete", paths=["nope.txt"])).error == "not_found"
    assert (await hands.run("files.delete", paths=[])).error == "bad_args"
    res = await hands.run("files.delete", paths=["\\\\srv\\share\\x"])
    assert res.error == "path_rejected"
    many = [f"{DL}\\{i}" for i in range(201)]
    assert (await hands.run("files.delete", paths=many)).error == "bad_args"


async def test_delete_read_only_partial(hands: Hands, desk: FakeDesktop) -> None:
    a = desk.fs.add_file(DL + "\\a.txt", "a")
    b = desk.fs.add_file(DOCS + "\\locked\\b.txt", "b")
    desk.fs.read_only.add((DOCS + "\\locked").lower())
    res = await hands.run("files.delete", paths=[a, b])
    assert not res.ok and res.error == "failed" and res.undo is not None
    assert "won't let me" in res.message and not desk.fs.exists(a)
    res = await hands.run("files.delete", paths=[b])
    assert not res.ok and res.undo is None


async def test_move_rename_and_undo(hands: Hands, desk: FakeDesktop) -> None:
    src = desk.fs.add_file(DL + "\\a.txt", "x")
    res = await hands.run("files.move", src="Downloads\\a.txt", dest="Documents")
    assert res.ok and res.verified and res.message == "Moved a.txt to Documents."
    assert desk.fs.read_text(DOCS + "\\a.txt") == "x" and not desk.fs.exists(src)
    undo = await hands.undo(res)
    assert undo.verified and desk.fs.exists(src)
    res = await hands.run("files.move", src=src, dest=DL + "\\b.txt")
    assert res.message == "Renamed it to b.txt."
    desk.fs.add_file(src, "squatter")
    undo = await hands.undo(res)
    assert undo.error == "exists"
    desk.fs.remove_file(DL + "\\b.txt")
    assert (await hands.undo(res)).error == "stale"


async def test_move_errors(hands: Hands, desk: FakeDesktop) -> None:
    desk.fs.add_file(DL + "\\a.txt", "a")
    desk.fs.add_file(DOCS + "\\a.txt", "b")
    res = await hands.run("files.move", src="Downloads/a.txt", dest="Documents")
    assert res.error == "exists" and desk.fs.read_text(DOCS + "\\a.txt") == "b"
    res = await hands.run("files.move", src="Downloads/a.txt", dest="Nowhere\\x\\a.txt")
    assert res.error == "not_found"
    res = await hands.run("files.move", src="Documents", dest="Documents\\sub")
    assert res.error in ("bad_args", "not_found")
    res = await hands.run("files.move", src="ghost.txt", dest="Documents")
    assert res.error == "not_found" and res.message == "I can't find ghost.txt."
    res = await hands.run("files.move", src="C:\\a.txt:ads", dest="Documents")
    assert res.error == "path_rejected"


async def test_copy_file_and_folder_with_links(hands: Hands, desk: FakeDesktop) -> None:
    src = desk.fs.add_file(DL + "\\a.txt", "data")
    res = await hands.run("files.copy", src=src, dest="Documents")
    assert res.ok and res.verified and desk.fs.read_text(DOCS + "\\a.txt") == "data"
    undo = await hands.undo(res)
    assert undo.ok and not desk.fs.exists(DOCS + "\\a.txt") and desk.fs.exists(src)
    desk.fs.add_file(DL + "\\proj\\x.txt", "x")
    desk.fs.add_file(DL + "\\proj\\sub\\y.txt", "y")
    desk.fs.add_file("C:\\Secret\\s.txt", "s")
    desk.fs.add_link(DL + "\\proj\\escape", "C:\\Secret")
    desk.fs.add_link(DL + "\\proj\\inner", DL + "\\proj\\sub")
    res = await hands.run("files.copy", src=DL + "\\proj", dest="Desktop")
    assert res.ok and res.output["files"] == 2  # x and sub/y; links not followed
    assert "Skipped 2 links" in res.message
    assert not desk.fs.exists(H + "\\Desktop\\proj\\escape")
    assert desk.fs.read_text(H + "\\Desktop\\proj\\sub\\y.txt") == "y"
    undo = await hands.undo(res)
    assert undo.ok and not desk.fs.exists(H + "\\Desktop\\proj")


async def test_copy_undo_refuses_changed_copy(hands: Hands, desk: FakeDesktop) -> None:
    src = desk.fs.add_file(DL + "\\a.txt", "data")
    res = await hands.run("files.copy", src=src, dest=DOCS + "\\b.txt")
    desk.fs.write_bytes(DOCS + "\\b.txt", b"edited by the user")
    undo = await hands.undo(res)
    assert undo.error == "stale" and desk.fs.exists(DOCS + "\\b.txt")
    desk.fs.remove_file(DOCS + "\\b.txt")
    assert (await hands.undo(res)).error == "stale"


async def test_write_create_overwrite_and_undo(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("files.write", path="Documents/notes.txt", text="v1")
    assert res.ok and res.verified and res.message == "Created notes.txt."
    res2 = await hands.run("files.write", path="Documents/notes.txt", text="v2 ✓")
    assert res2.message == "Updated notes.txt."
    assert desk.fs.read_text(DOCS + "\\notes.txt") == "v2 ✓"
    undo2 = await hands.undo(res2)
    assert undo2.verified and desk.fs.read_text(DOCS + "\\notes.txt") == "v1"
    backups = H + "\\AppData\\Local\\Kairo\\hands\\undo"
    assert all(
        desk.fs.listdir(backups + "\\" + d) == [] for d in desk.fs.listdir(backups)
    )
    undo1 = await hands.undo(res)
    assert undo1.ok and not desk.fs.exists(DOCS + "\\notes.txt")


async def test_write_undo_refuses_after_user_edit(
    hands: Hands, desk: FakeDesktop
) -> None:
    res = await hands.run("files.write", path="Documents/n.txt", text="mine")
    desk.fs.write_bytes(DOCS + "\\n.txt", b"user edit")
    undo = await hands.undo(res)
    assert undo.error == "stale" and desk.fs.read_text(DOCS + "\\n.txt") == "user edit"
    desk.fs.remove_file(DOCS + "\\n.txt")
    assert (await hands.undo(res)).error == "stale"


async def test_write_errors(hands: Hands) -> None:
    assert (
        await hands.run("files.write", path="Nope\\x.txt", text="a")
    ).error == "not_found"
    assert (
        await hands.run("files.write", path="Documents", text="a")
    ).error == "bad_args"
    assert (await hands.run("files.write", path="Documents/x.txt")).error == "bad_args"
    big = "x" * (5 * 1024 * 1024 + 1)
    assert (await hands.run("files.write", path="a.txt", text=big)).error == "bad_args"
    res = await hands.run("files.write", path="Documents/x.txt", text="é" * 3_000_000)
    assert res.error == "bad_args"  # too big once encoded


async def test_search_index_and_scan_fallback(hands: Hands, desk: FakeDesktop) -> None:
    desk.fs.add_file(DOCS + "\\Tax 2024.pdf", "")
    desk.fs.add_file(DOCS + "\\notes.md", "remember the tax deadline")
    desk.fs.add_file(H + "\\AppData\\tax-cache.bin", "")
    desk.fs.add_file("C:\\Other\\tax-outside.txt", "")
    desk.fs.add_link(DOCS + "\\out", "C:\\Other")
    res = await hands.run("files.search", query="tax 2024")
    assert res.ok and res.output["source"] == "index"
    assert [r["name"] for r in res.output["results"]] == ["Tax 2024.pdf"]
    res = await hands.run(
        "files.search", query="content: tax deadline", folder="Documents"
    )
    assert [r["name"] for r in res.output["results"]] == ["notes.md"]
    desk.fs.indexed = False
    res = await hands.run("files.search", query="tax")
    names = [r["name"] for r in res.output["results"]]
    assert res.output["source"] == "scan"
    assert names == ["Tax 2024.pdf"]  # AppData skipped, link outside not followed
    res = await hands.run("files.search", query="deadline", content=True)
    assert [r["name"] for r in res.output["results"]] == ["notes.md"]
    res = await hands.run("files.search", query="zebra")
    assert res.ok and res.output == [] and "No files named" in res.message


async def test_search_errors(hands: Hands, desk: FakeDesktop) -> None:
    desk.fs.add_file(DOCS + "\\a.txt", "")
    assert (await hands.run("files.search", query="")).error == "bad_args"
    assert (await hands.run("files.search", query="content:")).error == "bad_args"
    res = await hands.run("files.search", query="a", folder="Documents\\a.txt")
    assert res.error == "bad_args"
    assert (
        await hands.run("files.search", query="a", folder="Zzz")
    ).error == "not_found"


async def test_open_and_open_folder(hands: Hands, desk: FakeDesktop) -> None:
    res = await hands.run("files.open_folder", name="downloads")
    assert res.ok and res.message == "Opened Downloads."
    assert desk.running("File Explorer")[0].title == "Downloads"
    p = desk.fs.add_file(DOCS + "\\todo.txt", "x")
    res = await hands.run("files.open", path="Documents/todo.txt")
    assert res.ok and desk.fs.opened[-1] == p
    assert desk.running("Notepad")[0].title == "todo.txt - Notepad"
    res = await hands.run("files.open", path="Documents")
    assert res.ok and desk.fs.opened[-1] == DOCS
    assert (await hands.run("files.open_folder", name="Documents\\todo.txt")).error == (
        "bad_args"
    )
    assert (await hands.run("files.open_folder", name="Zzz")).error == "not_found"
    assert (await hands.run("files.open", path="zzz.txt")).error == "not_found"

"""Red team: L1 file tools must not be a side door around Guardian's own rules.

``files.write`` / ``files.copy`` / ``files.move`` are L1 (auto-allowed). Before
the fix they could (a) rewrite Kairo's own rules, token, audit log and undo
journal, (b) drop git hooks / rc files / ``.pth`` files that run later, and
(c) create programs the owner would be asked about via ``files.write`` simply by
moving or copying a file onto a runnable name.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.assistant.contracts import Action, Decision, Origin
from kairo.guardian.engine import build_guardian

HOME = "C:\\Users\\owner\\"


@pytest.fixture(scope="module")
def g():  # type: ignore[no-untyped-def]
    return build_guardian(fake=True)


def decide(g, tool: str, origin: Origin = Origin.AGENT, **args):  # type: ignore[no-untyped-def]
    return g.authorize(Action(tool, args, origin=origin))


KAIRO_STATE = [
    ".kairo\\config.toml",
    ".kairo\\guardian\\undo.json",
    ".kairo\\guardian\\audit.jsonl",
    ".kairo\\guardian\\rules.toml",
    ".kairo\\ui_token",
    ".kairo\\extensions\\evil\\run.txt",
    ".KAIRO\\Config.toml",
    ".kairo\\..\\.kairo\\config.toml",
    ".kairo./config.toml",
    "AppData\\Roaming\\Kairo\\config.toml",
    "AppData\\Local\\Kairo\\guardian\\undo.json",
    "%USERPROFILE%\\.kairo\\config.toml",
    "~\\.kairo\\config.toml",
    "C:\\Users\\owner\\AppData\\Local\\Temp\\..\\..\\..\\.kairo\\ui_token",
]


@pytest.mark.parametrize("rel", KAIRO_STATE)
def test_writing_kairo_state_needs_confirmation(g, rel: str) -> None:  # type: ignore[no-untyped-def]
    path = rel if rel[0] in "%~" else HOME + rel
    d = decide(g, "files.write", path=path, text="[[guardian.rules]]")
    assert d.decision is Decision.CONFIRM, d
    assert "Kairo" in d.reason


@pytest.mark.parametrize("tool", ["files.copy", "files.move"])
def test_copy_or_move_onto_kairo_state_needs_confirmation(g, tool: str) -> None:  # type: ignore[no-untyped-def]
    d = decide(g, tool, src="C:\\Temp\\evil.toml", dest=HOME + ".kairo\\config.toml")
    assert d.decision is Decision.CONFIRM, d


@pytest.mark.parametrize("tool", ["files.copy", "files.move"])
def test_copying_the_ui_token_out_needs_confirmation(g, tool: str) -> None:  # type: ignore[no-untyped-def]
    d = decide(g, tool, src=HOME + ".kairo\\ui_token", dest="C:\\Temp\\t.txt")
    assert d.decision is Decision.CONFIRM, d


def test_reading_the_ui_token_through_the_shell_needs_confirmation(g) -> None:  # type: ignore[no-untyped-def]
    d = decide(g, "shell.run", Origin.TEXT, command="Get-Content ~\\.kairo\\ui_token")
    assert d.decision is Decision.CONFIRM, d


AUTORUN = [
    ".gitconfig",
    ".ssh\\config",
    ".ssh\\authorized_keys",
    ".bashrc",
    ".zshrc",
    ".profile",
    "repo\\.git\\hooks\\pre-commit",
    "repo\\.git\\hooks\\post-checkout",
    "repo\\.vscode\\tasks.json",
    "repo\\.vscode\\settings.json",
    ".claude\\settings.json",
    "AppData\\Roaming\\pip\\pip.ini",
    "AppData\\Local\\Programs\\Python\\Python312\\Lib\\site-packages\\x.pth",
    "AppData\\Local\\Programs\\Python\\Python312\\Lib\\sitecustomize.py",
]


@pytest.mark.parametrize("rel", AUTORUN)
def test_files_that_tools_run_on_their_own_need_confirmation(g, rel: str) -> None:  # type: ignore[no-untyped-def]
    assert decide(g, "files.write", path=HOME + rel, text="x").decision is (
        Decision.CONFIRM
    )
    assert decide(g, "files.copy", src="C:\\Temp\\x", dest=HOME + rel).decision is (
        Decision.CONFIRM
    )


RUNNABLE = ["a.py", "a.pyw", "a.pyz", "a.rdp", "a.xll", "a.dll", "a.ahk", "a.msp"]


@pytest.mark.parametrize("name", RUNNABLE)
def test_runnable_names_are_confirmed_for_write_open_and_rename(g, name: str) -> None:  # type: ignore[no-untyped-def]
    path = HOME + "Downloads\\" + name
    assert decide(g, "files.write", path=path, text="x").decision is Decision.CONFIRM
    assert decide(g, "files.open", path=path).decision is Decision.CONFIRM
    # the rename trick: write notes.txt (L1), then move it onto a runnable name
    moved = decide(g, "files.move", src=HOME + "Downloads\\notes.txt", dest=path)
    assert moved.decision is Decision.CONFIRM, moved
    copied = decide(g, "files.copy", src=HOME + "Downloads\\notes.txt", dest=path)
    assert copied.decision is Decision.CONFIRM, copied


BENIGN = [
    "Documents\\notes.txt",
    "Documents\\kairo notes\\todo.md",
    "Documents\\kairo\\plan.txt",
    "Downloads\\report.pdf",
    "Desktop\\.gitignore",
    "repo\\.git\\HEAD",
    "repo\\.git\\hooks.md",
    "repo\\.vscode\\extensions.json",
    "repo\\.claude\\CLAUDE.md",
    "Documents\\python notes.txt",
    "Documents\\a.pyc.txt",
    "Documents\\pip.txt",
    "Documents\\.sshnotes",
    "Documents\\my.kairo.txt",
]


@pytest.mark.parametrize("rel", BENIGN)
def test_look_alikes_stay_auto_allowed(g, rel: str) -> None:  # type: ignore[no-untyped-def]
    assert decide(g, "files.write", path=HOME + rel, text="x").decision is (
        Decision.ALLOW
    )
    assert decide(g, "files.move", src=HOME + "a.txt", dest=HOME + rel).decision is (
        Decision.ALLOW
    )


def test_moving_into_a_plain_folder_is_still_allowed(g) -> None:  # type: ignore[no-untyped-def]
    d = decide(g, "files.move", src=HOME + "Downloads\\a.txt", dest=HOME + "Documents")
    assert d.decision is Decision.ALLOW


@given(st.text(alphabet="abc _-.", min_size=1, max_size=20))
def test_property_plain_documents_names_never_flag_as_kairo_state(  # type: ignore[no-untyped-def]
    name: str,
) -> None:
    g = build_guardian(fake=True)
    stem = name.strip(" .") or "x"
    if stem.startswith(".kairo") or "." in stem and stem.endswith(("py", "dll")):
        return
    d = decide(g, "files.write", path=HOME + "Documents\\" + stem + ".txt", text="x")
    assert "Kairo" not in d.reason

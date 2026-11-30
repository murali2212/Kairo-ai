"""Path parsing and safety rules."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.hands.api import ErrorCode, HandsError
from kairo.hands.paths import (
    check_path_syntax,
    is_absolute,
    is_within,
    known_folder,
    resolve_user_path,
)

HOME = "C:\\Users\\Owner"
KNOWN = {
    "desktop": HOME + "\\Desktop",
    "documents": HOME + "\\Documents",
    "downloads": HOME + "\\Downloads",
    "pictures": HOME + "\\Pictures",
}


def resolve(raw: str, **kw: object) -> str:
    return resolve_user_path(raw, home=HOME, known_folders=KNOWN, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("~", HOME),
        ("~/notes.txt", HOME + "\\notes.txt"),
        ("~\\a\\..\\b.txt", HOME + "\\b.txt"),
        ("Downloads/report.pdf", HOME + "\\Downloads\\report.pdf"),
        ("downloads", HOME + "\\Downloads"),
        ("my documents\\x.docx", HOME + "\\Documents\\x.docx"),
        ("Photos", HOME + "\\Pictures"),
        ("projects\\kairo", HOME + "\\projects\\kairo"),
        ("C:/Temp/a.txt", "C:\\Temp\\a.txt"),
        ('"C:\\Program Files\\x"', "C:\\Program Files\\x"),
        ("D:\\data\\.\\x", "D:\\data\\x"),
    ],
)
def test_resolve_user_path(raw: str, expected: str) -> None:
    assert resolve(raw) == expected


def test_resolve_relative_to_base() -> None:
    assert resolve("a.txt", base="C:\\work") == "C:\\work\\a.txt"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "\\\\server\\share\\file.txt",
        "//server/share",
        "\\\\?\\C:\\x",
        "\\\\.\\PhysicalDrive0",
        "\\??\\C:\\x",
        "C:\\docs\\CON",
        "C:\\docs\\nul.txt",
        "C:\\docs\\com1",
        "C:\\docs\\LPT9.log",
        "C:\\a.txt:hidden",
        "C:relative.txt",
        "C:\\what?.txt",
        "C:\\a\\b.",
        "C:\\a \\b",
        "C:\\a\x00b",
        "C:\\tab\there",
        "\\rooted\\nodrive",
        "1:\\x",
    ],
)
def test_rejects_unsafe_windows_paths(bad: str) -> None:
    with pytest.raises(HandsError) as info:
        resolve(bad)
    assert info.value.code is ErrorCode.PATH_REJECTED
    assert info.value.message


def test_allowed_windows_edge_cases() -> None:
    check_path_syntax("C:\\console\\connection.txt")  # CON prefix but not CON
    check_path_syntax("C:\\a\\.gitignore")
    check_path_syntax("C:\\")


@pytest.mark.parametrize(
    "bad", ["/dev/sda", "/proc/self/environ", "/sys", "\\\\srv\\x", "/a\x01b"]
)
def test_posix_rejects(bad: str) -> None:
    with pytest.raises(HandsError):
        check_path_syntax(bad, "posix")


def test_posix_resolution() -> None:
    out = resolve_user_path(
        "~/x/../y", home="/home/me", known_folders={}, flavor="posix"
    )
    assert out == "/home/me/y"
    check_path_syntax("/home/me/devices.txt", "posix")


def test_is_absolute() -> None:
    assert is_absolute("C:\\x") and is_absolute("c:/x")
    assert not is_absolute("C:x") and not is_absolute("x\\y")
    assert is_absolute("/x", "posix") and not is_absolute("x", "posix")


def test_is_within() -> None:
    assert is_within("C:\\Users\\Owner\\Docs\\a", "c:\\users\\owner")
    assert is_within("C:\\Users\\Owner", "C:\\Users\\Owner\\")
    assert not is_within("C:\\Users\\OwnerX\\a", "C:\\Users\\Owner")
    assert not is_within("C:\\Users\\Owner\\..\\Other", "C:\\Users\\Owner")
    assert is_within("/a/b", "/a", "posix") and not is_within("/ab", "/a", "posix")
    assert not is_within("/A/b", "/a", "posix")  # case-sensitive on posix


def test_known_folder_aliases() -> None:
    assert known_folder("Downloads", KNOWN) == KNOWN["downloads"]
    assert known_folder("home", KNOWN, HOME) == HOME
    assert known_folder("music", KNOWN) is None  # alias known, folder absent
    assert known_folder("nonsense", KNOWN) is None


@given(st.text(max_size=60))
def test_resolve_never_returns_unc_or_device(raw: str) -> None:
    try:
        out = resolve(raw)
    except HandsError as exc:
        assert exc.code is ErrorCode.PATH_REJECTED
        return
    assert out[1:3] == ":\\"
    assert not out.startswith("\\\\")
    assert ":" not in out[2:]


@given(
    st.lists(
        st.text(alphabet="abcXYZ019 ._-", min_size=1, max_size=8),
        min_size=1,
        max_size=5,
    )
)
def test_relative_paths_stay_under_home_without_dotdot(parts: list[str]) -> None:
    raw = "\\".join(parts)
    try:
        out = resolve(raw)
    except HandsError:
        return
    if ".." not in parts:
        assert is_within(out, HOME) or any(
            is_within(out, folder) for folder in KNOWN.values()
        )

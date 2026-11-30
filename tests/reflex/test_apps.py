"""StaticAppIndex, sites and folders."""

from __future__ import annotations

import pytest

from kairo.assistant.interfaces import AppIndex
from kairo.reflex import StaticAppIndex
from kairo.reflex.apps import (
    KNOWN_APPS,
    bounded_distance,
    compact,
    resolve_folder,
    resolve_site,
)


@pytest.fixture(scope="module")
def index() -> StaticAppIndex:
    return StaticAppIndex()


def test_is_an_app_index(index: StaticAppIndex) -> None:
    assert isinstance(index, AppIndex)
    names = list(index.names())
    assert names == sorted(names, key=str.lower)
    assert "Spotify" in names and "Netflix" not in names  # browser-first apps


@pytest.mark.parametrize(
    ("spoken", "app"),
    [
        ("spotify", "Spotify"),
        ("spot if i", "Spotify"),
        ("spotifi", "Spotify"),
        ("vs code", "Visual Studio Code"),
        ("code", "Visual Studio Code"),
        ("visual studio code", "Visual Studio Code"),
        ("visual studio", "Visual Studio"),
        ("the chrome app", "Google Chrome"),
        ("my outlook", "Outlook"),
        ("whats app", "WhatsApp"),
        ("what's app", "WhatsApp"),
        ("power point", "PowerPoint"),
        ("one note", "OneNote"),
        ("notepad plus plus", "Notepad++"),
        ("file explorer", "File Explorer"),
        ("task manager", "Task Manager"),
        ("premiere pro", "Adobe Premiere Pro"),
        ("da vinci resolve", "DaVinci Resolve"),
        ("telegramm", "Telegram"),
        ("obsidiann", "Obsidian"),
        ("microsoft edge browser", "Microsoft Edge"),
        ("CHROME", "Google Chrome"),
    ],
)
def test_resolve(index: StaticAppIndex, spoken: str, app: str) -> None:
    assert index.resolve(spoken) == app


@pytest.mark.parametrize(
    "spoken",
    [
        "stream",
        "room",
        "world",
        "the door",
        "the deal with john",
        "file i was editing yesterday",
        "a new project",
        "",
        "the",
        "xyzzy",
        "one two three four five six seven",
        "spotify chrome edge slack teams zoom",
    ],
)
def test_resolve_rejects(index: StaticAppIndex, spoken: str) -> None:
    assert index.resolve(spoken) is None


def test_installed_restricts_and_extra_aliases() -> None:
    idx = StaticAppIndex(
        ["Google Chrome", "My Tool"], extra_aliases={"tooly": "My Tool", "x": "Missing"}
    )
    assert idx.resolve("chrome") == "Google Chrome"
    assert idx.resolve("spotify") is None
    assert idx.resolve("tooly") == "My Tool"
    assert idx.resolve("my tool") == "My Tool"
    assert idx.resolve("x") is None
    assert list(idx.names()) == ["Google Chrome", "My Tool"]


def test_ambiguous_fuzzy_match_returns_none() -> None:
    idx = StaticAppIndex(["Alphabet", "Alphabot"], extra_aliases={})
    assert idx.resolve("alphabet") == "Alphabet"
    assert idx.resolve("alphabat") is None  # distance 1 from both


def test_cache_is_bounded(index: StaticAppIndex) -> None:
    for i in range(5000):
        index.resolve(f"nothing {i}")
    assert len(index._cache) <= 4097


def test_every_known_app_resolves_by_canonical_name() -> None:
    idx = StaticAppIndex(list(KNOWN_APPS))
    for name in KNOWN_APPS:
        assert idx.resolve(name) == name


def test_helpers() -> None:
    assert compact("Spot if I!") == "spotifi"
    assert bounded_distance("kitten", "sitting", 3) == 3
    assert bounded_distance("kitten", "sitting", 1) == 2
    assert bounded_distance("abc", "abcdef", 1) == 2


@pytest.mark.parametrize(
    ("spoken", "url"),
    [
        ("gmail", "https://mail.google.com"),
        ("the youtube website", "https://www.youtube.com"),
        ("example.com", "https://example.com"),
        ("amazon dot in", "https://amazon.in"),
        ("https://example.org/x", "https://example.org/x"),
        ("report.pdf", None),
        ("my homework", None),
        ("notes.txt", None),
    ],
)
def test_resolve_site(spoken: str, url: str | None) -> None:
    assert resolve_site(spoken) == url


def test_resolve_folder() -> None:
    assert resolve_folder("my downloads folder") == "Downloads"
    assert resolve_folder("the documents directory") == "Documents"
    assert resolve_folder("secret stuff") is None

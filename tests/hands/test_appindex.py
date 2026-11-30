"""App index: aliases, fuzzy matching, ambiguity and caching."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from kairo.assistant.interfaces import AppIndex
from kairo.hands.api import AppEntry
from kairo.hands.appindex import CachedAppIndex, normalize, rank, score

APPS = [
    AppEntry("Google Chrome", exe="C:\\Program Files\\Google\\chrome.exe"),
    AppEntry("Chrome Remote Desktop", aumid="crd"),
    AppEntry("Spotify", aumid="SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"),
    AppEntry("Visual Studio Code", exe="Code.exe"),
    AppEntry("Visual Studio 2022", exe="devenv.exe"),
    AppEntry("Notepad", exe="notepad.exe"),
    AppEntry("Calculator", aumid="Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
    AppEntry("Microsoft Edge", exe="msedge.exe"),
    AppEntry("File Explorer", exe="explorer.exe"),
]


def index(apps: list[AppEntry] | None = None, **kw: object) -> CachedAppIndex:
    return CachedAppIndex(lambda: list(apps or APPS), **kw)  # type: ignore[arg-type]


def test_satisfies_protocol() -> None:
    assert isinstance(index(), AppIndex)


def test_resolve_common_names() -> None:
    idx = index()
    assert idx.resolve("chrome") == "Google Chrome"
    assert idx.resolve("Google Chrome") == "Google Chrome"
    assert idx.resolve("spotify") == "Spotify"
    assert idx.resolve("spotfy") == "Spotify"  # typo
    assert idx.resolve("vs code") == "Visual Studio Code"
    assert idx.resolve("vscode") == "Visual Studio Code"
    assert idx.resolve("calc") == "Calculator"
    assert idx.resolve("edge") == "Microsoft Edge"
    assert idx.resolve("explorer") == "File Explorer"
    assert idx.resolve("notepad.exe") == "Notepad"
    assert idx.resolve("devenv") == "Visual Studio 2022"  # exe name
    assert idx.resolve("chrome remote") == "Chrome Remote Desktop"


def test_unknown_and_empty() -> None:
    idx = index()
    assert idx.resolve("photoshop") is None
    assert idx.resolve("") is None
    assert not idx.lookup("photoshop").found


def test_ambiguous_name() -> None:
    result = index().lookup("visual studio")
    assert result.ambiguous and result.match is None
    names = {m.entry.name for m in result.candidates}
    assert names == {"Visual Studio Code", "Visual Studio 2022"}
    assert index().resolve("visual studio") is None


def test_alias_ignored_when_target_missing() -> None:
    idx = index([AppEntry("Chrome Canary", exe="chrome.exe")])
    assert idx.resolve("chrome") == "Chrome Canary"  # via the exe name


def test_names_and_entry() -> None:
    idx = index()
    assert "Spotify" in idx.names()
    assert idx.entry("spotify") == APPS[2]
    assert idx.entry("nope") is None


def test_normalize() -> None:
    assert normalize("  Microsoft® Word.exe ") == "microsoft word"
    assert normalize("Notepad++") == "notepad++"


@given(st.text(max_size=30))
def test_score_bounds(text: str) -> None:
    for app in APPS:
        assert 0.0 <= score(text, app) <= 1.0
    ranked = rank(text, APPS)
    assert [m.score for m in ranked] == sorted((m.score for m in ranked), reverse=True)


@given(st.sampled_from(APPS))
def test_exact_name_always_resolves(app: AppEntry) -> None:
    assert index().resolve(app.name.upper()) == app.name


def test_refresh_interval_and_background_refresh() -> None:
    now = [1000.0]
    calls: list[int] = []
    apps = list(APPS[:2])
    started = threading.Event()
    release = threading.Event()

    def loader() -> list[AppEntry]:
        calls.append(1)
        if len(calls) > 1:
            started.set()
            assert release.wait(2)
        return list(apps)

    idx = CachedAppIndex(loader, refresh_s=60, clock=lambda: now[0])
    assert idx.resolve("chrome") == "Google Chrome" and len(calls) == 1
    idx.resolve("chrome")
    assert len(calls) == 1  # fresh: no reload
    apps.append(AppEntry("Spotify"))
    now[0] += 61
    assert idx.resolve("spotify") is None  # stale snapshot still answers
    assert started.wait(2)
    assert idx.resolve("spotify") is None  # one refresh at a time
    release.set()
    deadline = time.time() + 2
    while idx.resolve("spotify") is None and time.time() < deadline:
        time.sleep(0.01)
    assert idx.resolve("spotify") == "Spotify" and len(calls) == 2


def test_loader_failure_keeps_old_snapshot() -> None:
    state = {"fail": False}

    def loader() -> list[AppEntry]:
        if state["fail"]:
            raise OSError("powershell missing")
        return list(APPS)

    now = [0.0]
    idx = CachedAppIndex(loader, refresh_s=1, background=False, clock=lambda: now[0])
    assert idx.resolve("spotify") == "Spotify"
    state["fail"] = True
    now[0] += 5
    assert idx.refresh() == len(APPS)
    assert idx.resolve("spotify") == "Spotify"


def test_disk_cache_round_trip(tmp_path: Path) -> None:
    path = str(tmp_path / "apps.json")
    idx = index(cache_path=path)
    assert idx.refresh() == len(APPS)
    payload = json.loads(Path(path).read_text())
    assert len(payload["apps"]) == len(APPS)

    def boom() -> list[AppEntry]:
        raise AssertionError("cache should answer first")

    fresh = CachedAppIndex(boom, cache_path=path, refresh_s=3600)
    assert fresh.resolve("spotify") == "Spotify"


def test_corrupt_cache_ignored(tmp_path: Path) -> None:
    path = tmp_path / "apps.json"
    path.write_text("{not json")
    idx = index(cache_path=str(path))
    assert idx.resolve("notepad") == "Notepad"


def test_dedupes_and_drops_blank_names() -> None:
    idx = index([AppEntry("Notepad"), AppEntry("notepad"), AppEntry("  ")])
    assert list(idx.names()) == ["Notepad"]


def test_resolve_is_fast() -> None:
    many = APPS + [AppEntry(f"Tool {i} Suite") for i in range(300)]
    idx = index(many)
    idx.resolve("warm")
    start = time.perf_counter()
    for _ in range(20):
        idx.resolve("spotify")
    per_call_ms = (time.perf_counter() - start) * 1000 / 20
    assert per_call_ms < 25

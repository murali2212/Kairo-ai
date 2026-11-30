"""Installed-app index with aliases and fuzzy matching (implements ``AppIndex``).

The index holds a snapshot of the Start-menu apps (see
``kairo.hands.windows.apps`` for the Windows enumerator). Lookups never block
on enumeration once a snapshot exists: a stale snapshot is refreshed in a
background thread while the old one keeps answering. A JSON cache file makes
the first lookup after a restart instant too.

Scoring (highest wins):

==========================================  =====
exact name or alias                         1.00
exact name ignoring spaces ("vscode")       0.98
exact executable name ("chrome", "code")    0.97
all spoken words are words of the name      0.75 + 0.2 * coverage (+0.03 if first)
spoken words are word prefixes              0.70 + 0.15 * coverage
close spelling ("spotfy")                   0.85 * similarity (>= 0.8 only)
==========================================  =====

Two candidates within :data:`AMBIGUITY_MARGIN` of each other are ambiguous:
``resolve`` returns None and ``lookup`` reports both.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional, Sequence

from kairo.hands.api import AppEntry

logger = logging.getLogger(__name__)

AMBIGUITY_MARGIN = 0.03
MIN_SCORE = 0.62

# spoken alias -> canonical app names it may refer to (first installed wins)
ALIASES: dict[str, tuple[str, ...]] = {
    "chrome": ("Google Chrome",),
    "google": ("Google Chrome",),
    "edge": ("Microsoft Edge",),
    "browser": ("Microsoft Edge", "Google Chrome", "Firefox"),
    "firefox": ("Firefox", "Mozilla Firefox"),
    "vs code": ("Visual Studio Code",),
    "vscode": ("Visual Studio Code",),
    "code": ("Visual Studio Code",),
    "word": ("Word", "Microsoft Word"),
    "excel": ("Excel", "Microsoft Excel"),
    "powerpoint": ("PowerPoint", "Microsoft PowerPoint"),
    "outlook": ("Outlook", "Outlook (new)", "Microsoft Outlook"),
    "teams": ("Microsoft Teams", "Microsoft Teams (work or school)"),
    "onenote": ("OneNote", "Microsoft OneNote"),
    "explorer": ("File Explorer",),
    "file explorer": ("File Explorer",),
    "files": ("File Explorer",),
    "calc": ("Calculator",),
    "settings": ("Settings",),
    "terminal": ("Terminal", "Windows Terminal"),
    "cmd": ("Command Prompt",),
    "command prompt": ("Command Prompt",),
    "powershell": ("Windows PowerShell", "PowerShell"),
    "task manager": ("Task Manager",),
    "control panel": ("Control Panel",),
    "store": ("Microsoft Store",),
    "paint": ("Paint",),
    "snipping tool": ("Snipping Tool",),
    "photos": ("Photos",),
    "camera": ("Camera",),
    "clock": ("Clock",),
    "mail": ("Mail", "Outlook (new)"),
    "calendar": ("Calendar",),
    "whatsapp": ("WhatsApp",),
    "notepad": ("Notepad",),
    "obs": ("OBS Studio",),
    "vlc": ("VLC media player",),
}


def normalize(name: str) -> str:
    """Lower-case words: punctuation and ``.exe`` dropped, spaces collapsed."""
    text = name.lower().strip()
    text = re.sub(r"\.exe\b", "", text)
    text = re.sub(r"[™®©]", "", text)
    text = re.sub(r"[^\w+#]+", " ", text)
    return " ".join(text.split())


def _squash(name: str) -> str:
    return normalize(name).replace(" ", "")


@dataclass(frozen=True, slots=True)
class AppMatch:
    entry: AppEntry
    score: float


@dataclass(slots=True)
class LookupResult:
    """Outcome of :meth:`CachedAppIndex.lookup`."""

    query: str
    match: Optional[AppEntry] = None
    candidates: list[AppMatch] = field(default_factory=list)

    @property
    def ambiguous(self) -> bool:
        return self.match is None and len(self.candidates) > 1

    @property
    def found(self) -> bool:
        return self.match is not None


def score(spoken: str, entry: AppEntry) -> float:
    """How well ``spoken`` names ``entry`` (0..1)."""
    q = normalize(spoken)
    if not q:
        return 0.0
    name = normalize(entry.name)
    if q == name:
        return 1.0
    if q.replace(" ", "") == name.replace(" ", ""):
        return 0.98
    stem = normalize(entry.exe_stem) if entry.exe else ""
    if stem and q.replace(" ", "") == stem.replace(" ", ""):
        return 0.97
    q_words, n_words = q.split(), name.split()
    best = 0.0
    if all(w in n_words for w in q_words):
        coverage = len(q_words) / len(n_words)
        best = 0.75 + 0.2 * coverage + (0.03 if n_words[0] == q_words[0] else 0.0)
    elif all(any(n.startswith(w) for n in n_words) for w in q_words) and (len(q) >= 3):
        coverage = sum(len(w) for w in q_words) / max(1, len(name.replace(" ", "")))
        best = 0.70 + 0.15 * coverage
    ratio = max(
        difflib.SequenceMatcher(None, q, name).ratio(),
        difflib.SequenceMatcher(None, q, stem).ratio() if stem else 0.0,
    )
    if ratio >= 0.8:
        best = max(best, 0.85 * ratio)
    return min(best, 0.96)


def rank(spoken: str, entries: Sequence[AppEntry]) -> list[AppMatch]:
    """All entries scoring at least :data:`MIN_SCORE`, best first. Aliases that
    point at an installed app score 1.0."""
    q = normalize(spoken)
    by_name = {normalize(e.name): e for e in entries}
    out: dict[str, AppMatch] = {}
    for target in ALIASES.get(q, ()):
        entry = by_name.get(normalize(target))
        if entry is not None:
            out[entry.name] = AppMatch(entry, 1.0)
            break
    for entry in entries:
        if entry.name in out:
            continue
        s = score(q, entry)
        if s >= MIN_SCORE:
            out[entry.name] = AppMatch(entry, s)
    return sorted(out.values(), key=lambda m: (-m.score, len(m.entry.name)))


def decide(spoken: str, matches: list[AppMatch]) -> LookupResult:
    if not matches:
        return LookupResult(spoken)
    top = matches[0]
    close = [m for m in matches if top.score - m.score <= AMBIGUITY_MARGIN]
    if len(close) > 1 and top.score < 1.0:
        return LookupResult(spoken, None, close)
    return LookupResult(spoken, top.entry, matches[:5])


Loader = Callable[[], list[AppEntry]]


class CachedAppIndex:
    """``AppIndex`` over a periodically refreshed snapshot of installed apps."""

    def __init__(
        self,
        loader: Loader,
        *,
        refresh_s: float = 6 * 3600.0,
        cache_path: Optional[str] = None,
        background: bool = True,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._loader = loader
        self._refresh_s = refresh_s
        self._cache_path = cache_path
        self._background = background
        self._clock = clock
        self._entries: list[AppEntry] = []
        self._loaded_at: Optional[float] = None
        self._lock = threading.Lock()
        self._refreshing = False
        self._load_cache_file()

    # -- AppIndex protocol -------------------------------------------------

    def resolve(self, spoken: str) -> Optional[str]:
        """Canonical app name, or None if nothing (or nothing unique) matches."""
        result = self.lookup(spoken)
        return result.match.name if result.match else None

    def names(self) -> Sequence[str]:
        return [e.name for e in self.entries()]

    # -- richer API ----------------------------------------------------------

    def lookup(self, spoken: str) -> LookupResult:
        return decide(spoken, rank(spoken, self.entries()))

    def entry(self, name: str) -> Optional[AppEntry]:
        key = normalize(name)
        return next((e for e in self.entries() if normalize(e.name) == key), None)

    def entries(self) -> list[AppEntry]:
        self._ensure_fresh()
        return self._entries

    def refresh(self) -> int:
        """Re-enumerate now (blocking). Returns the number of apps."""
        try:
            entries = _dedupe(self._loader())
        except Exception:  # an enumerator failure must not break lookups
            logger.warning("app enumeration failed", exc_info=True)
            with self._lock:
                self._loaded_at = self._clock()  # back off until next interval
            return len(self._entries)
        with self._lock:
            self._entries = entries
            self._loaded_at = self._clock()
        self._save_cache_file()
        return len(entries)

    @property
    def stale(self) -> bool:
        return self._loaded_at is None or (
            self._clock() - self._loaded_at >= self._refresh_s
        )

    # -- internals -------------------------------------------------------------

    def _ensure_fresh(self) -> None:
        if not self.stale:
            return
        if not self._entries or not self._background:
            self.refresh()
            return
        with self._lock:
            if self._refreshing:
                return
            self._refreshing = True

        def run() -> None:
            try:
                self.refresh()
            finally:
                self._refreshing = False

        threading.Thread(target=run, name="kairo-app-index", daemon=True).start()

    def _load_cache_file(self) -> None:
        if not self._cache_path or not os.path.exists(self._cache_path):
            return
        try:
            with open(self._cache_path, encoding="utf-8") as fh:
                payload = json.load(fh)
            self._entries = [AppEntry(**e) for e in payload["apps"]]
            self._loaded_at = float(payload["saved_at"])
        except (OSError, ValueError, KeyError, TypeError):
            logger.info("ignoring unreadable app cache %s", self._cache_path)

    def _save_cache_file(self) -> None:
        if not self._cache_path:
            return
        try:
            os.makedirs(os.path.dirname(self._cache_path) or ".", exist_ok=True)
            tmp = self._cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "saved_at": self._loaded_at,
                        "apps": [asdict(e) for e in self._entries],
                    },
                    fh,
                )
            os.replace(tmp, self._cache_path)
        except OSError:
            logger.info("could not write app cache %s", self._cache_path)


def _dedupe(entries: Sequence[AppEntry]) -> list[AppEntry]:
    seen: dict[str, AppEntry] = {}
    for e in entries:
        if e.name.strip():
            seen.setdefault(normalize(e.name), e)
    return sorted(seen.values(), key=lambda e: e.name.lower())


__all__ = [
    "ALIASES",
    "AMBIGUITY_MARGIN",
    "AppMatch",
    "CachedAppIndex",
    "LookupResult",
    "decide",
    "normalize",
    "rank",
    "score",
]

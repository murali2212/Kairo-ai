"""Spoken app, site and folder names.

``StaticAppIndex`` is a simple :class:`~kairo.assistant.interfaces.AppIndex`
backed by an alias table of common Windows apps. The real index (Start menu,
``shell:AppsFolder``, AUMIDs) lives in ``kairo.hands`` and follows the same
protocol; this one is used in tests, on non-Windows hosts and as a fallback.

Fuzzy matching handles speech misrecognitions ("spot if i" -> Spotify) by
comparing *compacted* names (lowercase alphanumerics only) with a bounded edit
distance that grows with the name length. Short names must match exactly, so
"stream" never becomes Steam and "room" never becomes Zoom.
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping, Optional, Sequence

# canonical name -> spoken aliases (the canonical name is always an alias too)
KNOWN_APPS: dict[str, tuple[str, ...]] = {
    "Visual Studio Code": (
        "vs code",
        "vscode",
        "code",
        "visual studio code",
        "v s code",
        "bs code",
        "vs coat",
        "we s code",
        "visual code",
    ),
    "Visual Studio": ("visual studio",),
    "Google Chrome": ("chrome", "google chrome", "crome", "krome", "chrome browser"),
    "Microsoft Edge": ("edge", "microsoft edge", "edge browser", "ms edge"),
    "Firefox": ("firefox", "fire fox", "mozilla", "mozilla firefox"),
    "Brave": ("brave", "brave browser"),
    "Opera": ("opera", "opera gx", "opera browser"),
    "Word": ("word", "ms word", "microsoft word", "word document"),
    "Excel": ("excel", "ms excel", "microsoft excel", "excel sheet"),
    "PowerPoint": ("powerpoint", "power point", "ppt", "ms powerpoint"),
    "Outlook": ("outlook", "microsoft outlook", "ms outlook", "out look"),
    "Microsoft Teams": ("teams", "microsoft teams", "ms teams"),
    "OneNote": ("onenote", "one note", "microsoft onenote"),
    "OneDrive": ("onedrive", "one drive"),
    "Spotify": ("spotify", "spot if i", "spot a fly", "spotty fly", "spotify music"),
    "Discord": ("discord", "dis cord"),
    "Slack": ("slack",),
    "WhatsApp": ("whatsapp", "whats app", "what's app", "watsapp", "whatsapp desktop"),
    "Telegram": ("telegram", "tele gram", "telegram desktop"),
    "Zoom": ("zoom", "zoom meetings", "zoom app"),
    "Skype": ("skype",),
    "Notepad": ("notepad", "note pad", "notes app"),
    "Notepad++": ("notepad plus plus", "notepad++", "notepad plus"),
    "Calculator": ("calculator", "calc", "calculator app"),
    "File Explorer": (
        "file explorer",
        "explorer",
        "windows explorer",
        "file manager",
        "files",
        "this pc",
        "my computer",
    ),
    "Settings": (
        "windows settings",
        "pc settings",
        "system settings",
        "computer settings",
        "settings app",
    ),
    "Windows Terminal": ("terminal", "windows terminal"),
    "PowerShell": ("powershell", "power shell", "windows powershell"),
    "Command Prompt": ("command prompt", "cmd", "command line"),
    "Task Manager": ("task manager", "taskmanager"),
    "Control Panel": ("control panel",),
    "Photos": ("photos", "photos app", "microsoft photos"),
    "Paint": ("paint", "ms paint", "microsoft paint"),
    "Snipping Tool": ("snipping tool", "snip tool", "snipping", "snip and sketch"),
    "Camera": ("camera", "camera app", "webcam"),
    "Clock": ("clock", "clock app", "alarms app"),
    "Calendar": ("calendar", "calendar app"),
    "Mail": ("mail", "mail app", "windows mail"),
    "Microsoft Store": ("microsoft store", "windows store", "app store", "store"),
    "Microsoft To Do": ("microsoft to do", "to do", "todo", "ms to do"),
    "Sticky Notes": ("sticky notes", "sticky note", "stickies"),
    "Media Player": ("media player", "windows media player"),
    "Steam": ("steam",),
    "Epic Games Launcher": ("epic games", "epic games launcher", "epic launcher"),
    "Xbox": ("xbox", "xbox app", "game pass"),
    "OBS Studio": ("obs", "obs studio", "o b s"),
    "Adobe Premiere Pro": (
        "premiere pro",
        "premiere",
        "adobe premiere",
        "adobe premiere pro",
        "premier pro",
    ),
    "Adobe After Effects": ("after effects", "adobe after effects"),
    "Adobe Photoshop": ("photoshop", "adobe photoshop", "photo shop"),
    "Adobe Illustrator": ("illustrator", "adobe illustrator"),
    "Adobe Acrobat": ("acrobat", "adobe acrobat", "acrobat reader", "adobe reader"),
    "CapCut": ("capcut", "cap cut", "cap cot"),
    "DaVinci Resolve": (
        "davinci resolve",
        "davinci",
        "da vinci resolve",
        "da vinci",
        "resolve",
    ),
    "Clipchamp": ("clipchamp", "clip champ"),
    "Audacity": ("audacity",),
    "Blender": ("blender",),
    "VLC media player": ("vlc", "vlc player", "vlc media player"),
    "Figma": ("figma", "fig ma"),
    "Canva": ("canva", "canva app"),
    "Notion": ("notion", "notion app"),
    "Obsidian": ("obsidian", "ob sidian"),
    "Evernote": ("evernote", "ever note"),
    "Todoist": ("todoist",),
    "Trello": ("trello",),
    "PyCharm": ("pycharm", "py charm", "pie charm"),
    "IntelliJ IDEA": ("intellij", "intellij idea", "intelli j"),
    "Android Studio": ("android studio",),
    "Cursor": ("cursor", "cursor editor", "cursor ide"),
    "Postman": ("postman", "post man"),
    "Docker Desktop": ("docker", "docker desktop"),
    "GitHub Desktop": ("github desktop", "git hub desktop"),
    "Git Bash": ("git bash",),
    "Unity Hub": ("unity", "unity hub"),
    "ChatGPT": ("chatgpt", "chat gpt", "chatgpt app"),
    "Claude": ("claude", "claude app", "claude desktop"),
    "Microsoft Copilot": ("copilot", "microsoft copilot"),
    "Netflix": ("netflix",),
    "Prime Video": ("prime video", "amazon prime video"),
    "Thunderbird": ("thunderbird",),
    "Signal": ("signal", "signal app"),
    "1Password": ("1password", "one password"),
    "Bitwarden": ("bitwarden", "bit warden"),
    "Dropbox": ("dropbox", "drop box"),
    "Google Drive": ("google drive desktop",),
    "Remote Desktop Connection": ("remote desktop", "remote desktop connection", "rdp"),
    "Sound Recorder": ("sound recorder", "voice recorder"),
    "Arc": ("arc browser",),
    "Vivaldi": ("vivaldi",),
}

# Apps usually used in the browser on Windows: not "installed" by default.
_WEB_FIRST = frozenset(
    {
        "Netflix",
        "Prime Video",
        "Canva",
        "ChatGPT",
        "Claude",
        "Google Drive",
        "Arc",
        "Vivaldi",
        "Trello",
    }
)

KNOWN_SITES: dict[str, str] = {
    "gmail": "https://mail.google.com",
    "g mail": "https://mail.google.com",
    "google mail": "https://mail.google.com",
    "youtube": "https://www.youtube.com",
    "you tube": "https://www.youtube.com",
    "yt": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "github": "https://github.com",
    "git hub": "https://github.com",
    "google": "https://www.google.com",
    "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "google sheets": "https://sheets.google.com",
    "google calendar": "https://calendar.google.com",
    "google maps": "https://maps.google.com",
    "google photos": "https://photos.google.com",
    "chatgpt": "https://chatgpt.com",
    "chat gpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "linkedin": "https://www.linkedin.com",
    "linked in": "https://www.linkedin.com",
    "twitter": "https://x.com",
    "instagram": "https://www.instagram.com",
    "insta": "https://www.instagram.com",
    "facebook": "https://www.facebook.com",
    "reddit": "https://www.reddit.com",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "hotstar": "https://www.hotstar.com",
    "jio hotstar": "https://www.hotstar.com",
    "prime video": "https://www.primevideo.com",
    "stack overflow": "https://stackoverflow.com",
    "stackoverflow": "https://stackoverflow.com",
    "wikipedia": "https://www.wikipedia.org",
    "hacker news": "https://news.ycombinator.com",
    "canva": "https://www.canva.com",
    "whatsapp web": "https://web.whatsapp.com",
    "outlook web": "https://outlook.live.com",
    "perplexity": "https://www.perplexity.ai",
    "pinterest": "https://www.pinterest.com",
    "twitch": "https://www.twitch.tv",
    "spotify web": "https://open.spotify.com",
    "notion web": "https://www.notion.so",
}

KNOWN_FOLDERS: dict[str, str] = {
    "downloads": "Downloads",
    "download": "Downloads",
    "documents": "Documents",
    "docs": "Documents",
    "document": "Documents",
    "desktop": "Desktop",
    "pictures": "Pictures",
    "picture": "Pictures",
    "music": "Music",
    "videos": "Videos",
    "video": "Videos",
}

_EDGE_WORDS = re.compile(
    r"^(?:the|my|a|an|our)\s+|\s+(?:app|application|program|software|window|"
    r"browser window|browser)$"
)
_FOLDER_EDGES = re.compile(r"^(?:the|my)\s+|\s+(?:folder|directory|dir)$")
_SITE_EDGES = re.compile(r"^(?:the|my)\s+|\s+(?:website|site|web site|page|dot com)$")
_DOMAIN = re.compile(
    r"^(?:https?://)?(?:www\.)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*"
    r"\.(?:com|in|org|net|io|ai|dev|co|app|edu|gov|me|tv|uk|us|info|so|xyz|gg|ly|"
    r"co\.in|co\.uk)(?:/\S*)?$"
)


def compact(text: str) -> str:
    """Lowercase alphanumerics only ("Spot if I" -> "spotifi")."""
    return re.sub(r"[^a-z0-9+]", "", text.lower())


def clean_slot(text: str) -> str:
    text = text.strip()
    prev = None
    while prev != text:
        prev = text
        text = _EDGE_WORDS.sub("", text).strip()
    return text


def bounded_distance(a: str, b: str, limit: int) -> int:
    """Levenshtein distance, or ``limit + 1`` once it is known to exceed ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        best = cur[0]
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            best = min(best, cur[j])
        if best > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def _fuzzy_limit(length: int) -> int:
    if length >= 9:
        return 2
    if length >= 6:
        return 1
    return 0


class StaticAppIndex:
    """An :class:`AppIndex` over a fixed set of installed apps.

    ``installed`` lists canonical names (from :data:`KNOWN_APPS` or new ones);
    ``None`` means "every known desktop app except browser-first ones".
    ``extra_aliases`` maps extra spoken forms to canonical names.
    """

    def __init__(
        self,
        installed: Iterable[str] | None = None,
        *,
        extra_aliases: Mapping[str, str] | None = None,
    ) -> None:
        if installed is None:
            names = [n for n in KNOWN_APPS if n not in _WEB_FIRST]
        else:
            names = list(dict.fromkeys(installed))
        self._names: tuple[str, ...] = tuple(sorted(names, key=str.lower))
        self._alias: dict[str, str] = {}
        for name in self._names:
            for alias in (name, *KNOWN_APPS.get(name, ())):
                self._alias.setdefault(compact(alias), name)
        for alias, name in (extra_aliases or {}).items():
            if name in self._names:
                self._alias[compact(alias)] = name
        self._by_first: dict[str, list[str]] = {}
        for key in self._alias:
            if key:
                self._by_first.setdefault(key[0], []).append(key)
        self._cache: dict[str, Optional[str]] = {}

    def names(self) -> Sequence[str]:
        return self._names

    def resolve(self, spoken: str) -> Optional[str]:
        """Canonical installed app for a spoken name, or None."""
        if spoken in self._cache:
            return self._cache[spoken]
        result = self._resolve(spoken)
        if len(self._cache) > 4096:
            self._cache.clear()
        self._cache[spoken] = result
        return result

    def _resolve(self, spoken: str) -> Optional[str]:
        whole = compact(spoken)
        if whole in self._alias and len(spoken.split()) <= 5:
            return self._alias[whole]
        slot = clean_slot(spoken.lower())
        if not slot or len(slot.split()) > 5:
            return None
        key = compact(slot)
        if not key:
            return None
        hit = self._alias.get(key)
        if hit:
            return hit
        if key.endswith("s") and key[:-1] in self._alias and len(key) > 5:
            return self._alias[key[:-1]]
        limit = _fuzzy_limit(len(key))
        if not limit:
            return None
        best: list[tuple[int, str]] = []
        for cand in self._by_first.get(key[0], ()):
            if _fuzzy_limit(len(cand)) == 0:
                continue
            d = bounded_distance(key, cand, limit)
            if d <= limit:
                best.append((d, self._alias[cand]))
        if not best:
            return None
        best.sort()
        top = best[0][0]
        winners = {name for d, name in best if d == top}
        return winners.pop() if len(winners) == 1 else None


def resolve_site(spoken: str) -> Optional[str]:
    """Known site name or a spoken/typed domain -> URL."""
    slot = spoken.strip()
    prev = None
    while prev != slot:
        prev = slot
        slot = _SITE_EDGES.sub("", slot).strip()
    if slot in KNOWN_SITES:
        return KNOWN_SITES[slot]
    domain = re.sub(r"\s+dot\s+", ".", slot)
    if " " in domain or re.search(
        r"\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|png|jpe?g|zip"
        r"|mp[34]|py|md|exe)$",
        domain,
    ):
        return None
    if _DOMAIN.match(domain):
        return domain if domain.startswith("http") else "https://" + domain
    return None


def resolve_folder(spoken: str) -> Optional[str]:
    slot = spoken.strip()
    prev = None
    while prev != slot:
        prev = slot
        slot = _FOLDER_EDGES.sub("", slot).strip()
    return KNOWN_FOLDERS.get(slot)


__all__ = [
    "KNOWN_APPS",
    "KNOWN_FOLDERS",
    "KNOWN_SITES",
    "StaticAppIndex",
    "bounded_distance",
    "clean_slot",
    "compact",
    "resolve_folder",
    "resolve_site",
]

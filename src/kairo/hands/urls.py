"""URL helpers for ``web.*`` and ``media.play`` (pure)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, quote_plus, urlsplit

SITES: dict[str, str] = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "google mail": "https://mail.google.com",
    "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com",
    "google calendar": "https://calendar.google.com",
    "outlook": "https://outlook.live.com",
    "hotmail": "https://outlook.live.com",
    "github": "https://github.com",
    "stack overflow": "https://stackoverflow.com",
    "stackoverflow": "https://stackoverflow.com",
    "reddit": "https://www.reddit.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "facebook": "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "linkedin": "https://www.linkedin.com",
    "wikipedia": "https://www.wikipedia.org",
    "amazon": "https://www.amazon.com",
    "netflix": "https://www.netflix.com",
    "twitch": "https://www.twitch.tv",
    "whatsapp": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "bing": "https://www.bing.com",
    "duckduckgo": "https://duckduckgo.com",
    "spotify web": "https://open.spotify.com",
    "notion": "https://www.notion.so",
    "figma": "https://www.figma.com",
}

_HOST = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9¡-￿](?:[a-z0-9¡-￿-]{0,61}"
    r"[a-z0-9¡-￿])?\.)+[a-z¡-￿]{2,63}",
    re.I,
)
_LOCAL_HOST = re.compile(r"localhost|\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-f:]+\]", re.I)


def normalize_web_target(text: str) -> str:
    """An ``http(s)`` URL for a URL, bare domain or known site name.

    Other schemes (``javascript:``, ``file:``, ``data:``...) are refused with
    ``ValueError``, as is anything that is neither a URL nor a known site.
    """
    raw = (text or "").strip().strip("<>\"'")
    if not raw:
        raise ValueError("no URL given")
    key = " ".join(raw.lower().removesuffix(".com").split())
    if key in SITES:
        return SITES[key]
    if re.match(r"^[a-z][a-z0-9+.-]*:", raw, re.I) and not re.match(
        r"^[^/]+:\d+(/|$)", raw
    ):
        scheme = raw.split(":", 1)[0].lower()
        if scheme not in ("http", "https"):
            raise ValueError(f"only web links can be opened, not {scheme}: links")
        url = raw
    elif raw.startswith("//"):
        url = "https:" + raw
    else:
        url = "https://" + raw
    if any(c.isspace() for c in url):
        raise ValueError(f"{text!r} is not a web address")
    parts = urlsplit(url)
    host = (parts.hostname or "").rstrip(".")
    if not host or not (_HOST.fullmatch(host) or _LOCAL_HOST.fullmatch(host)):
        raise ValueError(f"{text!r} is not a web address")
    if parts.username or parts.password:
        raise ValueError("links with embedded credentials are refused")
    return url


def spotify_search_uri(query: str) -> str:
    return "spotify:search:" + quote(" ".join(query.split()), safe="")


def youtube_search_url(query: str) -> str:
    return "https://www.youtube.com/results?search_query=" + quote_plus(
        " ".join(query.split())
    )


@dataclass(frozen=True, slots=True)
class SearchResult:
    title: str
    url: str
    snippet: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url, "snippet": self.snippet}


def parse_search_results(text: str, limit: int = 10) -> list[SearchResult]:
    """Parse the platform ``web_search`` tool's shared output format::

        ### Title
        Source: https://...
        Summary: ...

    Blocks are separated by ``---`` lines.
    """
    results: list[SearchResult] = []
    for block in re.split(r"\n\s*---\s*\n", text or ""):
        title = re.search(r"^###\s*(.+)$", block, re.M)
        url = re.search(r"^Source:\s*(\S+)", block, re.M)
        if not title or not url:
            continue
        summary = re.search(r"^Summary:\s*(.*)", block, re.M | re.S)
        snippet = " ".join(summary.group(1).split())[:400] if summary else ""
        results.append(SearchResult(title.group(1).strip(), url.group(1), snippet))
        if len(results) >= limit:
            break
    return results


__all__ = [
    "SITES",
    "SearchResult",
    "normalize_web_target",
    "parse_search_results",
    "spotify_search_uri",
    "youtube_search_url",
]

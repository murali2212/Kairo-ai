#!/usr/bin/env python3
"""Search and download free media with license checks and attribution records.

Providers: openverse (images, audio; no key), wikimedia (images; no key),
pexels (images, videos; PEXELS_API_KEY), pixabay (images, videos;
PIXABAY_API_KEY), unsplash (images; UNSPLASH_ACCESS_KEY). Keys come from the
environment or the OS keychain (``keyring`` service "kairo"); they are never
printed.

Every download writes ``<file>.attribution.json`` next to the file and adds a
line to ``CREDITS.md`` in the same folder.

    python gather.py search openverse "mountain sunrise" --kind image
    python gather.py get openverse "mountain sunrise" ./assets --count 3
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import urlparse

import httpx

USER_AGENT = "KairoResourceGatherer/1.0 (desktop assistant; python-httpx)"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
DEFAULT_MAX_BYTES = 500 * 1024 * 1024

KEY_ENV = {
    "pexels": "PEXELS_API_KEY",
    "pixabay": "PIXABAY_API_KEY",
    "unsplash": "UNSPLASH_ACCESS_KEY",
}

# Licenses that allow reuse (including commercial) without asking the author.
COMMERCIAL_OK = {"cc0", "pdm", "by", "by-sa", "pexels", "pixabay", "unsplash"}
NONCOMMERCIAL = {"by-nc", "by-nc-sa", "by-nc-nd", "nc-sampling+"}
NO_DERIVATIVES = {"by-nd", "by-nc-nd"}
LICENSE_URLS = {
    "pexels": "https://www.pexels.com/license/",
    "pixabay": "https://pixabay.com/service/license-summary/",
    "unsplash": "https://unsplash.com/license",
}
_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/flac": ".flac",
}


class GatherError(RuntimeError):
    """A provider, license or download problem."""


@dataclass
class Asset:
    """One search result, normalised across providers."""

    provider: str
    id: str
    kind: str  # image | video | audio
    title: str
    download_url: str
    page_url: str
    creator: str = ""
    creator_url: str = ""
    license: str = ""  # normalised code: cc0, by, by-sa, pexels, ...
    license_version: str = ""
    license_url: str = ""
    width: int = 0
    height: int = 0
    duration: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)

    def attribution(self) -> str:
        """Human-readable credit line (TASL: title, author, source, license)."""
        who = self.creator or "unknown author"
        lic = license_label(self.license, self.license_version)
        if self.provider == "unsplash":
            return f"Photo by {who} on Unsplash ({self.page_url})"
        if self.license in ("cc0", "pdm"):
            return f'"{self.title}" by {who} ({self.page_url}), {lic}'
        return f'"{self.title}" by {who} ({self.page_url}), licensed {lic}'


def license_label(code: str, version: str = "") -> str:
    if code in ("pexels", "pixabay", "unsplash"):
        return f"{code.capitalize()} License"
    if code == "pdm":
        return "Public Domain Mark"
    if code == "cc0":
        return "CC0 1.0"
    return f"CC {code.upper()} {version}".strip()


def normalize_license(text: str) -> tuple[str, str]:
    """``"CC BY-SA 4.0"`` -> ``("by-sa", "4.0")``; unknown -> ``("", "")``."""
    t = text.strip().lower().replace("_", "-")
    if not t:
        return "", ""
    if t in ("pdm", "public domain", "public-domain", "pd") or t.startswith(
        "public domain"
    ):
        return "pdm", ""
    if t in ("cc0", "cc-zero") or t.startswith("cc0") or "cc-zero" in t:
        return "cc0", "1.0"
    m = re.match(
        r"^(?:cc[\s-]+)?((?:by|nc|sa|nd)(?:[\s-]+(?:by|nc|sa|nd))*)\s*([0-9.]*)", t
    )
    if m and m.group(1).startswith("by"):
        code = re.sub(r"[\s-]+", "-", m.group(1))
        return code, m.group(2)
    if t in COMMERCIAL_OK or t in NONCOMMERCIAL or t in NO_DERIVATIVES:
        return t, ""
    return "", ""


@dataclass(frozen=True)
class LicenseCheck:
    ok: bool
    reason: str


def check_license(
    asset: Asset, *, commercial: bool = True, modify: bool = True
) -> LicenseCheck:
    """May this asset be used as intended?

    ``commercial``: monetised channel, client work, ads. ``modify``: cropped,
    edited, captioned, put in a video (almost every creator use).
    """
    code = asset.license
    if not code:
        return LicenseCheck(False, "unknown license: do not use without permission")
    if code in NO_DERIVATIVES and modify:
        return LicenseCheck(False, f"{license_label(code)} forbids edits/remixes")
    if code in NONCOMMERCIAL and commercial:
        return LicenseCheck(False, f"{license_label(code)} forbids commercial use")
    if code in COMMERCIAL_OK or code in NONCOMMERCIAL or code in NO_DERIVATIVES:
        needs = (
            "" if code in ("cc0", "pdm", "pexels", "pixabay") else "; credit required"
        )
        if code == "by-sa":
            needs += "; share derivatives under CC BY-SA"
        return LicenseCheck(
            True, f"{license_label(code, asset.license_version)}{needs}"
        )
    return LicenseCheck(False, f"license '{code}' is not on the allow list")


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def get_key(provider: str) -> str | None:
    env = KEY_ENV.get(provider)
    if not env:
        return None
    value = os.environ.get(env)
    if value:
        return value
    try:
        import keyring  # optional; the OS keychain (Windows Credential Manager)

        return keyring.get_password("kairo", env) or None
    except Exception:
        return None


def _need_key(provider: str, key: str | None) -> str:
    key = key or get_key(provider)
    if not key:
        raise GatherError(
            f"{provider} needs an API key: set {KEY_ENV[provider]} or ask Kairo to "
            f"store it (keys.request) - free at the provider's developer page"
        )
    return key


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=True
    )


def _get_json(client: httpx.Client, url: str, **kw: Any) -> Any:
    try:
        resp = client.get(url, **kw)
    except httpx.HTTPError as exc:
        raise GatherError(f"request failed: {exc.__class__.__name__}") from exc
    if resp.status_code in (401, 403):
        raise GatherError(f"{urlparse(url).netloc}: unauthorized (check the API key)")
    if resp.status_code == 429:
        raise GatherError(f"{urlparse(url).netloc}: rate limited, try later")
    if resp.status_code >= 400:
        raise GatherError(f"{urlparse(url).netloc}: HTTP {resp.status_code}")
    return resp.json()


def _openverse(
    client: httpx.Client,
    query: str,
    kind: str,
    n: int,
    key: str | None,
    commercial: bool,
) -> list[Asset]:
    if kind not in ("image", "audio"):
        raise GatherError("openverse supports image and audio")
    params: dict[str, Any] = {"q": query, "page_size": n}
    if commercial:
        params["license_type"] = "commercial,modification"
    data = _get_json(client, f"https://api.openverse.org/v1/{kind}s/", params=params)
    out = []
    for r in data.get("results", []):
        code, version = normalize_license(str(r.get("license", "")))
        out.append(
            Asset(
                provider="openverse",
                id=str(r.get("id", "")),
                kind=kind,
                title=str(r.get("title") or "Untitled"),
                download_url=str(r.get("url", "")),
                page_url=str(r.get("foreign_landing_url") or ""),
                creator=str(r.get("creator") or ""),
                creator_url=str(r.get("creator_url") or ""),
                license=code,
                license_version=str(r.get("license_version") or version),
                license_url=str(r.get("license_url") or ""),
                width=int(r.get("width") or 0),
                height=int(r.get("height") or 0),
                duration=float(r.get("duration") or 0) / 1000.0,
                extra={"source": r.get("source") or r.get("provider")},
            )
        )
    return out


_TAG_RE = re.compile(r"<[^>]+>")


def _wikimedia(
    client: httpx.Client,
    query: str,
    kind: str,
    n: int,
    key: str | None,
    commercial: bool,
) -> list[Asset]:
    if kind != "image":
        raise GatherError("wikimedia search here supports images")
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": 6,
        "gsrlimit": n,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
    }
    data = _get_json(client, "https://commons.wikimedia.org/w/api.php", params=params)
    out = []
    for page in (data.get("query", {}).get("pages", {}) or {}).values():
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})

        def mv(name: str) -> str:
            return _TAG_RE.sub("", str(meta.get(name, {}).get("value", ""))).strip()

        code, version = normalize_license(mv("LicenseShortName"))
        out.append(
            Asset(
                provider="wikimedia",
                id=str(page.get("pageid", "")),
                kind="image",
                title=str(page.get("title", "")).removeprefix("File:"),
                download_url=str(info.get("url", "")),
                page_url=str(info.get("descriptionurl", "")),
                creator=mv("Artist"),
                license=code,
                license_version=version,
                license_url=mv("LicenseUrl"),
                width=int(info.get("width") or 0),
                height=int(info.get("height") or 0),
            )
        )
    return out


def _pexels(
    client: httpx.Client,
    query: str,
    kind: str,
    n: int,
    key: str | None,
    commercial: bool,
) -> list[Asset]:
    headers = {"Authorization": _need_key("pexels", key)}
    params = {"query": query, "per_page": n}
    out = []
    if kind == "image":
        data = _get_json(
            client, "https://api.pexels.com/v1/search", params=params, headers=headers
        )
        for p in data.get("photos", []):
            out.append(
                Asset(
                    provider="pexels",
                    id=str(p["id"]),
                    kind="image",
                    title=str(p.get("alt") or f"Pexels photo {p['id']}"),
                    download_url=str(p.get("src", {}).get("original", "")),
                    page_url=str(p.get("url", "")),
                    creator=str(p.get("photographer", "")),
                    creator_url=str(p.get("photographer_url", "")),
                    license="pexels",
                    license_url=LICENSE_URLS["pexels"],
                    width=int(p.get("width") or 0),
                    height=int(p.get("height") or 0),
                )
            )
    elif kind == "video":
        data = _get_json(
            client,
            "https://api.pexels.com/videos/search",
            params=params,
            headers=headers,
        )
        for v in data.get("videos", []):
            files = sorted(
                (
                    f
                    for f in v.get("video_files", [])
                    if f.get("file_type") == "video/mp4"
                ),
                key=lambda f: (f.get("width") or 0) * (f.get("height") or 0),
            )
            best = next(
                (f for f in reversed(files) if (f.get("height") or 0) <= 2160),
                files[-1] if files else {},
            )
            out.append(
                Asset(
                    provider="pexels",
                    id=str(v["id"]),
                    kind="video",
                    title=f"Pexels video {v['id']}",
                    download_url=str(best.get("link", "")),
                    page_url=str(v.get("url", "")),
                    creator=str(v.get("user", {}).get("name", "")),
                    creator_url=str(v.get("user", {}).get("url", "")),
                    license="pexels",
                    license_url=LICENSE_URLS["pexels"],
                    width=int(best.get("width") or 0),
                    height=int(best.get("height") or 0),
                    duration=float(v.get("duration") or 0),
                )
            )
    else:
        raise GatherError("pexels supports image and video")
    return out


def _pixabay(
    client: httpx.Client,
    query: str,
    kind: str,
    n: int,
    key: str | None,
    commercial: bool,
) -> list[Asset]:
    params = {
        "key": _need_key("pixabay", key),
        "q": query,
        "per_page": max(3, n),
        "safesearch": "true",
    }
    out = []
    if kind == "image":
        data = _get_json(client, "https://pixabay.com/api/", params=params)
        for h in data.get("hits", [])[:n]:
            out.append(
                Asset(
                    provider="pixabay",
                    id=str(h["id"]),
                    kind="image",
                    title=str(h.get("tags") or f"Pixabay image {h['id']}"),
                    download_url=str(h.get("largeImageURL", "")),
                    page_url=str(h.get("pageURL", "")),
                    creator=str(h.get("user", "")),
                    license="pixabay",
                    license_url=LICENSE_URLS["pixabay"],
                    width=int(h.get("imageWidth") or 0),
                    height=int(h.get("imageHeight") or 0),
                )
            )
    elif kind == "video":
        data = _get_json(client, "https://pixabay.com/api/videos/", params=params)
        for h in data.get("hits", [])[:n]:
            vids = h.get("videos", {})
            best = vids.get("large") or vids.get("medium") or {}
            out.append(
                Asset(
                    provider="pixabay",
                    id=str(h["id"]),
                    kind="video",
                    title=str(h.get("tags") or f"Pixabay video {h['id']}"),
                    download_url=str(best.get("url", "")),
                    page_url=str(h.get("pageURL", "")),
                    creator=str(h.get("user", "")),
                    license="pixabay",
                    license_url=LICENSE_URLS["pixabay"],
                    width=int(best.get("width") or 0),
                    height=int(best.get("height") or 0),
                    duration=float(h.get("duration") or 0),
                )
            )
    else:
        raise GatherError("pixabay supports image and video")
    return out


def _unsplash(
    client: httpx.Client,
    query: str,
    kind: str,
    n: int,
    key: str | None,
    commercial: bool,
) -> list[Asset]:
    if kind != "image":
        raise GatherError("unsplash supports images")
    headers = {
        "Authorization": f"Client-ID {_need_key('unsplash', key)}",
        "Accept-Version": "v1",
    }
    data = _get_json(
        client,
        "https://api.unsplash.com/search/photos",
        params={"query": query, "per_page": n},
        headers=headers,
    )
    out = []
    for r in data.get("results", []):
        out.append(
            Asset(
                provider="unsplash",
                id=str(r["id"]),
                kind="image",
                title=str(
                    r.get("alt_description") or r.get("description") or "Unsplash photo"
                ),
                download_url=str(r.get("urls", {}).get("full", "")),
                page_url=str(r.get("links", {}).get("html", "")),
                creator=str(r.get("user", {}).get("name", "")),
                creator_url=str(r.get("user", {}).get("links", {}).get("html", "")),
                license="unsplash",
                license_url=LICENSE_URLS["unsplash"],
                width=int(r.get("width") or 0),
                height=int(r.get("height") or 0),
                extra={
                    "download_location": r.get("links", {}).get("download_location", "")
                },
            )
        )
    return out


PROVIDERS: dict[str, Callable[..., list[Asset]]] = {
    "openverse": _openverse,
    "wikimedia": _wikimedia,
    "pexels": _pexels,
    "pixabay": _pixabay,
    "unsplash": _unsplash,
}


def search(
    provider: str,
    query: str,
    *,
    kind: str = "image",
    count: int = 10,
    api_key: str | None = None,
    commercial: bool = True,
    client: httpx.Client | None = None,
) -> list[Asset]:
    """Search one provider; results are normalised :class:`Asset` objects."""
    if provider not in PROVIDERS:
        raise GatherError(
            f"unknown provider {provider!r}; use one of {sorted(PROVIDERS)}"
        )
    if not query.strip():
        raise GatherError("empty query")
    count = max(1, min(count, 50))
    own = client is None
    client = client or _client()
    try:
        return PROVIDERS[provider](client, query, kind, count, api_key, commercial)
    finally:
        if own:
            client.close()


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------


def _slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:limit].strip("-") or "asset"


def download(
    asset: Asset,
    dest_dir: str | Path,
    *,
    commercial: bool = True,
    modify: bool = True,
    max_bytes: int = DEFAULT_MAX_BYTES,
    api_key: str | None = None,
    client: httpx.Client | None = None,
) -> Path:
    """Download ``asset`` after a license check; write the attribution sidecar."""
    verdict = check_license(asset, commercial=commercial, modify=modify)
    if not verdict.ok:
        raise GatherError(f"refused {asset.provider}:{asset.id}: {verdict.reason}")
    parsed = urlparse(asset.download_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise GatherError(
            f"refused non-http download URL for {asset.provider}:{asset.id}"
        )
    folder = Path(dest_dir)
    folder.mkdir(parents=True, exist_ok=True)
    own = client is None
    client = client or _client()
    try:
        if asset.provider == "unsplash" and asset.extra.get("download_location"):
            # Required by the Unsplash API guidelines: count the download.
            _get_json(
                client,
                str(asset.extra["download_location"]),
                headers={
                    "Authorization": f"Client-ID {_need_key('unsplash', api_key)}"
                },
            )
        with client.stream("GET", asset.download_url) as resp:
            if resp.status_code >= 400:
                raise GatherError(f"download failed: HTTP {resp.status_code}")
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype and not (
                ctype.startswith(asset.kind + "/")
                or ctype == "application/octet-stream"
            ):
                raise GatherError(
                    f"unexpected content type {ctype!r} for a {asset.kind}"
                )
            declared = int(resp.headers.get("content-length") or 0)
            if declared > max_bytes:
                raise GatherError(f"file too large ({declared} bytes)")
            ext = _EXT.get(ctype) or Path(parsed.path).suffix.lower()[:6] or ".bin"
            target = (
                folder
                / f"{asset.provider}-{_slug(asset.id, 24)}-{_slug(asset.title)}{ext}"
            )
            partial = target.with_suffix(target.suffix + ".part")
            written = 0
            with open(partial, "wb") as fh:
                for chunk in resp.iter_bytes():
                    written += len(chunk)
                    if written > max_bytes:
                        fh.close()
                        partial.unlink(missing_ok=True)
                        raise GatherError(f"file too large (> {max_bytes} bytes)")
                    fh.write(chunk)
            partial.replace(target)
    finally:
        if own:
            client.close()
    write_attribution(target, asset, verdict)
    return target


def write_attribution(path: Path, asset: Asset, verdict: LicenseCheck) -> Path:
    """``<file>.attribution.json`` plus one line in the folder's CREDITS.md."""
    record = asdict(asset)
    record.pop("extra", None)
    record.update(
        file=path.name,
        attribution=asset.attribution(),
        license_name=license_label(asset.license, asset.license_version),
        license_check=verdict.reason,
        downloaded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    sidecar = path.with_name(path.name + ".attribution.json")
    sidecar.write_text(
        json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    credits = path.parent / "CREDITS.md"
    if not credits.exists():
        credits.write_text("# Credits\n\n", encoding="utf-8")
    with open(credits, "a", encoding="utf-8") as fh:
        fh.write(f"- `{path.name}`: {asset.attribution()}\n")
    return sidecar


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gather.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("search", "get"):
        p = sub.add_parser(name)
        p.add_argument("provider", choices=sorted(PROVIDERS))
        p.add_argument("query")
        if name == "get":
            p.add_argument("dest")
        p.add_argument("--kind", default="image", choices=["image", "video", "audio"])
        p.add_argument("--count", type=int, default=5)
        p.add_argument(
            "--personal",
            action="store_true",
            help="personal, non-commercial use (allows NC licenses)",
        )
        p.add_argument(
            "--no-modify",
            action="store_true",
            help="used unedited (allows ND licenses)",
        )
    a = ap.parse_args(argv)
    commercial, modify = not a.personal, not a.no_modify
    try:
        assets = search(
            a.provider, a.query, kind=a.kind, count=a.count, commercial=commercial
        )
        if a.cmd == "search":
            rows = []
            for asset in assets:
                v = check_license(asset, commercial=commercial, modify=modify)
                rows.append(
                    {**asdict(asset), "usable": v.ok, "license_check": v.reason}
                )
            print(json.dumps(rows, indent=2))
            return 0
        saved, skipped = [], []
        for asset in assets:
            try:
                saved.append(
                    str(download(asset, a.dest, commercial=commercial, modify=modify))
                )
            except GatherError as exc:
                skipped.append(str(exc))
        print(json.dumps({"saved": saved, "skipped": skipped}, indent=2))
        return 0 if saved or not assets else 1
    except GatherError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

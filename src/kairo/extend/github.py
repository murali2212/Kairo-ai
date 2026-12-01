"""GitHub REST API helpers: repo metadata and the tarball fallback.

Used only for GitHub-hosted repos. The HTTP client is injectable so tests
never touch the network. Tarballs are extracted by hand (regular files only,
no links, no absolute or ``..`` paths, per-file and total size caps) so a
hostile archive cannot write outside the target directory.
"""

from __future__ import annotations

import os
import stat
import tarfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Protocol, runtime_checkable

from kairo.extend.urls import RepoRef

API = "https://api.github.com"
MAX_TARBALL_BYTES = 300 * 1024 * 1024
MAX_TREE_BYTES = 500 * 1024 * 1024


class FetchError(RuntimeError):
    """The repository could not be downloaded."""


@runtime_checkable
class HttpClient(Protocol):
    def get_json(self, url: str, *, timeout: float) -> Any: ...

    def download(
        self, url: str, dest: Path, *, max_bytes: int, timeout: float
    ) -> None: ...


class HttpxClient:
    """Default client (lazy ``httpx`` import). Anonymous requests only."""

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "kairo-extend",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    def get_json(self, url: str, *, timeout: float) -> Any:
        import httpx

        resp = httpx.get(url, headers=self.headers, timeout=timeout)
        if resp.status_code >= 400:
            raise FetchError(f"GitHub API returned {resp.status_code} for {url}")
        return resp.json()

    def download(self, url: str, dest: Path, *, max_bytes: int, timeout: float) -> None:
        import httpx

        total = 0
        with httpx.stream(
            "GET", url, headers=self.headers, timeout=timeout, follow_redirects=True
        ) as resp:
            if resp.status_code >= 400:
                raise FetchError(f"Download failed with HTTP {resp.status_code}")
            with open(dest, "wb") as fh:
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise FetchError("The repository archive is too large")
                    fh.write(chunk)


@dataclass(slots=True)
class RepoMetadata:
    archived: bool = False
    pushed_at: str = ""
    license: str = ""  # SPDX id from GitHub's license detection
    default_branch: str = ""
    size_kb: int = 0
    description: str = ""


def repo_metadata(
    http: HttpClient, ref: RepoRef, *, timeout: float = 10.0
) -> RepoMetadata:
    data = http.get_json(f"{API}/repos/{ref.owner}/{ref.repo}", timeout=timeout)
    if not isinstance(data, dict):
        raise FetchError("Unexpected GitHub API response")
    lic = data.get("license") or {}
    spdx = lic.get("spdx_id", "") if isinstance(lic, dict) else ""
    return RepoMetadata(
        archived=bool(data.get("archived", False)),
        pushed_at=str(data.get("pushed_at") or ""),
        license="" if spdx in {None, "NOASSERTION"} else str(spdx or ""),
        default_branch=str(data.get("default_branch") or ""),
        size_kb=int(data.get("size") or 0),
        description=str(data.get("description") or ""),
    )


def commit_sha(http: HttpClient, ref: RepoRef, *, timeout: float = 10.0) -> str:
    target = ref.ref or "HEAD"
    data = http.get_json(
        f"{API}/repos/{ref.owner}/{ref.repo}/commits/{target}", timeout=timeout
    )
    sha = data.get("sha", "") if isinstance(data, dict) else ""
    if not isinstance(sha, str) or len(sha) != 40:
        raise FetchError("GitHub did not return a commit for that ref")
    return sha


@dataclass(slots=True)
class ExtractResult:
    omitted: list[str] = field(default_factory=list)
    symlinks: list[str] = field(default_factory=list)


def _safe_rel(name: str) -> PurePosixPath | None:
    """Strip the archive's top directory; None if the path is unsafe/empty."""
    parts = PurePosixPath(name).parts
    if not parts or name.startswith("/") or "\\" in name:
        return None
    rel = parts[1:]
    if not rel or any(p in {"..", "."} or ":" in p for p in rel):
        return None
    return PurePosixPath(*rel)


def extract_tarball(archive: Path, dest: Path, *, max_blob_bytes: int) -> ExtractResult:
    """Extract regular files from a GitHub tarball into *dest* safely."""
    result = ExtractResult()
    total = 0
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:*") as tar:
        for member in tar:
            rel = _safe_rel(member.name)
            if rel is None:
                continue
            if member.issym() or member.islnk():
                result.symlinks.append(rel.as_posix())
                continue
            if member.isdir() or not member.isfile():
                continue
            if member.size > max_blob_bytes:
                result.omitted.append(rel.as_posix())
                continue
            total += member.size
            if total > MAX_TREE_BYTES:
                raise FetchError("The repository is too large to inspect")
            target = dest.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tar.extractfile(member)
            if src is None:
                continue
            with src, open(target, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)
            if member.mode & stat.S_IXUSR and os.name != "nt":
                target.chmod(0o755)
    return result


def download_tree(
    http: HttpClient,
    ref: RepoRef,
    sha: str,
    dest: Path,
    *,
    max_blob_bytes: int,
    timeout: float = 120.0,
) -> ExtractResult:
    """Download the tarball for *sha* and extract it into *dest*."""
    archive = dest.parent / f"{dest.name}.tar.gz"
    try:
        http.download(
            f"{API}/repos/{ref.owner}/{ref.repo}/tarball/{sha}",
            archive,
            max_bytes=MAX_TARBALL_BYTES,
            timeout=timeout,
        )
        return extract_tarball(archive, dest, max_blob_bytes=max_blob_bytes)
    except (tarfile.TarError, OSError) as exc:
        raise FetchError(f"Could not unpack the repository archive: {exc}") from exc
    finally:
        archive.unlink(missing_ok=True)


__all__ = [
    "FetchError",
    "HttpClient",
    "HttpxClient",
    "RepoMetadata",
    "commit_sha",
    "download_tree",
    "extract_tarball",
    "repo_metadata",
]

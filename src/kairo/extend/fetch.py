"""Fetch a repository snapshot into the extension cache without running it.

Git path (preferred)::

    git clone --depth 1 --filter=blob:limit=5m --no-checkout --single-branch \
        [--branch <ref>] -- <url> <tmp>
    git rev-list --objects --missing=print HEAD   # which blobs were too big
    git checkout HEAD --pathspec-from-file=...    # regular files only

Commit SHAs are fetched with ``git init`` + ``git fetch --depth 1 origin <sha>``.
Symlinks and submodules are never materialised and blobs over the size limit
are never downloaded (they are listed as omitted). Git runs with
``GIT_ALLOW_PROTOCOL=https`` (``file`` too in test mode), no terminal prompts,
no LFS smudging and no hooks. Nothing from the repository is executed.

When git is unavailable or fails for a GitHub repo and an HTTP client is
configured, the GitHub tarball is used instead.

The cache holds one plain tree per commit:
``<cache>/<host>/<owner>/<repo>/<sha>/{tree/, source.json}``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from kairo.extend.github import (
    FetchError,
    HttpClient,
    commit_sha,
    download_tree,
    repo_metadata,
)
from kairo.extend.runner import CommandResult, CommandRunner
from kairo.extend.urls import RepoRef

MAX_BLOB_BYTES = 5 * 1024 * 1024
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SHORT_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


@dataclass(slots=True)
class FetchedSource:
    """A materialised snapshot of a repository at one commit."""

    url: str
    commit: str
    tree: Path  # repository root on disk
    method: str  # "git" | "tarball" | "cache"
    omitted: list[str] = field(default_factory=list)
    symlinks: list[str] = field(default_factory=list)
    submodules: list[str] = field(default_factory=list)
    last_commit_at: float = 0.0
    archived: bool = False
    api_license: str = ""

    def to_meta(self) -> dict[str, object]:
        data = asdict(self)
        data.pop("tree")
        return data


def _rmtree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


class SourceFetcher:
    """Downloads repository snapshots into a per-commit cache."""

    def __init__(
        self,
        cache_dir: Path,
        runner: CommandRunner,
        *,
        allow_file_urls: bool = False,
        http: HttpClient | None = None,
        git_timeout: float = 180.0,
        max_blob_bytes: int = MAX_BLOB_BYTES,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self._runner = runner
        self._allow_file = allow_file_urls
        self._http = http
        self._timeout = git_timeout
        self._max_blob = max_blob_bytes

    # ------------------------------------------------------------------ cache
    def _commit_dir(self, ref: RepoRef, commit: str) -> Path:
        return (
            self.cache_dir / ref.host / ref.owner.replace("/", "__") / ref.repo / commit
        )

    def cached(self, ref: RepoRef, commit: str) -> FetchedSource | None:
        """Return the cached snapshot for *commit*, or None."""
        if not _SHA_RE.match(commit or ""):
            return None
        base = self._commit_dir(ref, commit)
        meta_file, tree = base / "source.json", base / "tree"
        if not (meta_file.is_file() and tree.is_dir()):
            return None
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return FetchedSource(
            url=str(meta.get("url", ref.clone_url)),
            commit=commit,
            tree=tree,
            method="cache",
            omitted=list(meta.get("omitted", [])),
            symlinks=list(meta.get("symlinks", [])),
            submodules=list(meta.get("submodules", [])),
            last_commit_at=float(meta.get("last_commit_at", 0.0)),
            archived=bool(meta.get("archived", False)),
            api_license=str(meta.get("api_license", "")),
        )

    def _store(self, ref: RepoRef, fetched: FetchedSource) -> FetchedSource:
        """Publish the snapshot atomically (rename); concurrent fetches share it."""
        base = self._commit_dir(ref, fetched.commit)
        staging = fetched.tree.parent / "stage"
        staging.mkdir()
        shutil.move(str(fetched.tree), str(staging / "tree"))
        (staging / "source.json").write_text(
            json.dumps(fetched.to_meta(), indent=2), encoding="utf-8"
        )
        base.parent.mkdir(parents=True, exist_ok=True)
        if self.cached(ref, fetched.commit) is None:
            if base.exists():  # leftover without source.json: unusable
                _rmtree(base)
            try:
                os.rename(staging, base)
            except OSError:
                pass  # another fetch published the same commit first
        existing = self.cached(ref, fetched.commit)
        if existing is None:
            raise FetchError("Could not store the downloaded repository")
        existing.method = fetched.method
        return existing

    # ------------------------------------------------------------------ fetch
    def fetch(self, ref: RepoRef) -> FetchedSource:
        """Fetch *ref* (cache hit when the ref is a full SHA already cached)."""
        if ref.is_local and not self._allow_file:
            raise FetchError("Local repositories are not allowed")
        if _SHA_RE.match(ref.ref):
            hit = self.cached(ref, ref.ref)
            if hit is not None:
                return hit
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp_root = self.cache_dir / ".tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="fetch-", dir=tmp_root))
        try:
            try:
                fetched = self._fetch_git(ref, work)
            except FetchError as git_error:
                if not (ref.is_github and self._http is not None):
                    raise
                _rmtree(work)
                work.mkdir(parents=True)
                try:
                    fetched = self._fetch_tarball(ref, work)
                except FetchError as tar_error:
                    raise FetchError(
                        f"{git_error}; tarball fallback: {tar_error}"
                    ) from tar_error
            if ref.is_github and self._http is not None:
                self._add_metadata(ref, fetched)
            return self._store(ref, fetched)
        finally:
            if work.exists():
                _rmtree(work)

    def _add_metadata(self, ref: RepoRef, fetched: FetchedSource) -> None:
        assert self._http is not None
        try:
            meta = repo_metadata(self._http, ref)
        except Exception:  # noqa: BLE001 - metadata is best-effort
            return
        fetched.archived = meta.archived
        fetched.api_license = meta.license

    def _git_env(self) -> dict[str, str]:
        return {
            "GIT_ALLOW_PROTOCOL": "https:file" if self._allow_file else "https",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_LITERAL_PATHSPECS": "1",
            "GCM_INTERACTIVE": "never",
        }

    def _git(
        self, args: list[str], cwd: Path | None = None, *, lazy: bool = False
    ) -> CommandResult:
        env = self._git_env()
        if lazy:
            env.pop("GIT_NO_LAZY_FETCH")
        argv = [
            "git",
            "-c",
            "core.symlinks=false",
            "-c",
            "core.hooksPath=" + str(Path(tempfile.gettempdir()) / "kairo-no-hooks"),
            "-c",
            "advice.detachedHead=false",
            *args,
        ]
        return self._runner.run(argv, cwd=cwd, timeout=self._timeout, env=env)

    def _check(self, res: CommandResult, what: str) -> CommandResult:
        if res.returncode == 127:
            raise FetchError("git is not installed")
        if not res.ok:
            raise FetchError(f"{what} failed: {res.summary()}")
        return res

    def _fetch_git(self, ref: RepoRef, work: Path) -> FetchedSource:
        repo = work / "repo"
        limit = f"blob:limit={self._max_blob}"
        if ref.ref and _SHORT_SHA_RE.match(ref.ref):
            self._check(self._git(["init", "-q", str(repo)]), "git init")
            for cfg in (
                ["remote", "add", "origin", ref.clone_url],
                ["config", "remote.origin.promisor", "true"],
                ["config", "remote.origin.partialclonefilter", limit],
            ):
                self._check(self._git(["-C", str(repo), *cfg]), "git config")
            self._check(
                self._git(
                    [
                        "-C",
                        str(repo),
                        "fetch",
                        "-q",
                        "--depth",
                        "1",
                        f"--filter={limit}",
                        "--no-tags",
                        "origin",
                        ref.ref,
                    ],
                    lazy=True,
                ),
                "git fetch",
            )
            head = "FETCH_HEAD"
        else:
            argv = [
                "clone",
                "-q",
                "--depth",
                "1",
                f"--filter={limit}",
                "--no-checkout",
                "--single-branch",
                "--no-tags",
            ]
            if ref.ref:
                argv += ["--branch", ref.ref]
            self._check(
                self._git([*argv, "--", ref.clone_url, str(repo)], lazy=True),
                "git clone",
            )
            head = "HEAD"
        commit = self._check(
            self._git(["-C", str(repo), "rev-parse", head]), "git rev-parse"
        ).stdout.strip()
        if not _SHA_RE.match(commit):
            raise FetchError("Could not determine the commit")
        listing = self._check(
            self._git(["-C", str(repo), "ls-tree", "-r", "-z", "--full-tree", head]),
            "git ls-tree",
        ).stdout
        missing_out = self._check(
            self._git(
                ["-C", str(repo), "rev-list", "--objects", "--missing=print", head]
            ),
            "git rev-list",
        ).stdout
        missing = {
            line[1:].strip()
            for line in missing_out.splitlines()
            if line.startswith("?")
        }
        files, omitted, symlinks, submodules = [], [], [], []
        for entry in filter(None, listing.split("\0")):
            meta, _, path = entry.partition("\t")
            mode, otype, oid = (meta.split() + ["", "", ""])[:3]
            if otype == "commit":
                submodules.append(path)
            elif mode == "120000":
                symlinks.append(path)
            elif oid in missing:
                omitted.append(path)
            elif otype == "blob":
                files.append(path)
        if files:
            spec = work / "pathspec"
            spec.write_bytes(b"\0".join(p.encode("utf-8") for p in files) + b"\0")
            self._check(
                self._git(
                    [
                        "-C",
                        str(repo),
                        "checkout",
                        "-q",
                        head,
                        f"--pathspec-from-file={spec}",
                        "--pathspec-file-nul",
                    ]
                ),
                "git checkout",
            )
        stamp = self._git(["-C", str(repo), "log", "-1", "--format=%ct", head])
        try:
            last = float(stamp.stdout.strip()) if stamp.ok else 0.0
        except ValueError:
            last = 0.0
        _rmtree(repo / ".git")
        return FetchedSource(
            url=ref.clone_url,
            commit=commit,
            tree=repo,
            method="git",
            omitted=sorted(omitted),
            symlinks=sorted(symlinks),
            submodules=sorted(submodules),
            last_commit_at=last,
        )

    def _fetch_tarball(self, ref: RepoRef, work: Path) -> FetchedSource:
        assert self._http is not None
        sha = commit_sha(self._http, ref)
        tree = work / "repo"
        extracted = download_tree(
            self._http, ref, sha, tree, max_blob_bytes=self._max_blob
        )
        return FetchedSource(
            url=ref.clone_url,
            commit=sha,
            tree=tree,
            method="tarball",
            omitted=sorted(extracted.omitted),
            symlinks=sorted(extracted.symlinks),
        )


__all__ = ["FetchError", "FetchedSource", "MAX_BLOB_BYTES", "SourceFetcher"]

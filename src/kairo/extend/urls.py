"""Parse and validate repository URLs for ``extend.inspect_repo`` / ``install_repo``.

Accepted forms (all normalised to an HTTPS clone URL without credentials):

* ``https://github.com/owner/repo`` (optional ``.git`` suffix, trailing slash,
  query string or fragment)
* ``https://github.com/owner/repo/tree/<ref>/<subdir>`` and
  ``https://github.com/owner/repo/blob/<ref>/<path/to/file>`` (the file's
  directory becomes the subdir)
* ``github.com/owner/repo`` (no scheme)
* ``git@github.com:owner/repo.git`` and ``ssh://git@github.com/owner/repo``,
  but only for the well-known public forges in :data:`SSH_HOSTS`
* ``owner/repo`` shorthand for GitHub
* GitLab (``https://gitlab.com/group/sub/repo/-/tree/<ref>/<subdir>``) and any
  other public HTTPS git host (``https://host/owner/repo``)

Rejected: ``file:`` and every scheme other than ``https`` (plus SSH to the
known forges), URLs with credentials, IP-literal / single-label / localhost
hosts, ``..`` segments, names that start with ``-`` (git argument injection),
whitespace and control characters.

A ``ref`` containing ``/`` cannot be told apart from a subdir in a
``/tree/`` URL; the first segment is taken as the ref.

``allow_file=True`` additionally accepts ``file:///abs/path`` URLs. It exists
for the test-suite only and is never enabled in production.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

GITHUB = "github.com"
GITLAB = "gitlab.com"
SSH_HOSTS = frozenset({GITHUB, GITLAB, "bitbucket.org", "codeberg.org"})
MAX_URL_LEN = 2048

_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_REF_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./+-]*$")
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9-]{1,63})+$")
_SCP_RE = re.compile(
    r"^(?P<user>[A-Za-z0-9_.-]+)@(?P<host>[A-Za-z0-9.-]+):(?P<path>.+)$"
)
_SHORTHAND_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_GITHUB_RESERVED = frozenset({"tree", "blob", "commit", "releases", "archive"})


class RepoUrlError(ValueError):
    """The URL is not an acceptable repository URL."""


@dataclass(frozen=True, slots=True)
class RepoRef:
    """A validated repository location."""

    host: str
    owner: str  # may contain "/" for GitLab subgroups
    repo: str
    ref: str = ""
    subdir: str = ""
    scheme: str = "https"
    local_path: str = ""  # only for file:// (tests)

    @property
    def is_github(self) -> bool:
        return self.host == GITHUB

    @property
    def is_local(self) -> bool:
        return self.scheme == "file"

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def clone_url(self) -> str:
        if self.is_local:
            # file:///C:/repo on Windows, file:///tmp/repo elsewhere
            sep = "/" if _WIN_DRIVE.match(self.local_path) else ""
            return f"file://{sep}{self.local_path}"
        return f"https://{self.host}/{self.owner}/{self.repo}.git"

    @property
    def web_url(self) -> str:
        if self.is_local:
            return self.clone_url
        return f"https://{self.host}/{self.owner}/{self.repo}"

    @property
    def canonical(self) -> str:
        """Stable identity of the source (ignores ref; keeps subdir)."""
        base = self.web_url.lower()
        return f"{base}#{self.subdir}" if self.subdir else base

    def default_name(self) -> str:
        """Extension name derived from the repo (and subdir) name."""
        base = self.repo
        if self.subdir:
            base = f"{self.repo}-{PurePosixPath(self.subdir).name}"
        return slugify(base)

    def owner_qualified_name(self) -> str:
        owner = self.owner.split("/")[-1]
        return slugify(f"{owner}-{self.default_name()}")


def slugify(text: str, *, max_len: int = 48) -> str:
    """Lowercase ``[a-z0-9-]`` slug; never empty."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or "extension"


def _check_name(value: str, what: str) -> str:
    if not _NAME_RE.match(value) or value in {".", ".."} or value.endswith(".lock"):
        raise RepoUrlError(f"Invalid {what}: {value!r}")
    return value


def _check_ref(ref: str) -> str:
    if not ref:
        return ""
    if (
        not _REF_RE.match(ref)
        or ".." in ref
        or "//" in ref
        or ref.endswith(("/", ".", ".lock"))
        or len(ref) > 255
    ):
        raise RepoUrlError(f"Invalid ref: {ref!r}")
    return ref


def _check_subdir(parts: list[str]) -> str:
    for part in parts:
        if part in {"", ".", ".."} or part.startswith("-"):
            raise RepoUrlError("Invalid path inside the repository")
        if any(ord(c) < 32 for c in part) or "\\" in part or "/" in part:
            raise RepoUrlError("Invalid path inside the repository")
    return "/".join(parts)


def _check_host(host: str) -> str:
    host = host.lower().rstrip(".")
    if host in {"localhost"} or host.endswith((".localhost", ".local", ".internal")):
        raise RepoUrlError(f"Refusing local host {host!r}")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise RepoUrlError("Refusing an IP-address host; use the repository's domain")
    if not _HOST_RE.match(host):
        raise RepoUrlError(f"Invalid host {host!r}")
    return host


def _strip_git(name: str) -> str:
    return name[:-4] if name.endswith(".git") else name


def _from_path(host: str, segments: list[str]) -> RepoRef:
    """Build a RepoRef from host + URL path segments (already split)."""
    segments = [unquote(s) for s in segments if s != ""]
    if host == GITLAB or "-" in segments:
        return _gitlab_like(host, segments)
    if len(segments) < 2:
        raise RepoUrlError("The URL needs both an owner and a repository name")
    owner = _check_name(segments[0], "owner")
    repo = _check_name(_strip_git(segments[1]), "repository name")
    rest = segments[2:]
    ref = subdir = ""
    if rest:
        kind = rest[0]
        if kind in {"tree", "blob"} and len(rest) >= 2:
            ref = _check_ref(rest[1])
            tail = rest[2:]
            if kind == "blob":
                tail = tail[:-1]  # path to a file -> its directory
            subdir = _check_subdir(tail)
        elif host == GITHUB and kind in _GITHUB_RESERVED | {"issues", "pulls", "wiki"}:
            pass  # other GitHub pages of the same repo: use the repo itself
        elif host == GITHUB:
            raise RepoUrlError("That GitHub URL does not point at a repository")
        else:
            raise RepoUrlError(
                "For this host, give the repository URL itself (https://host/owner/repo)"
            )
    return RepoRef(host=host, owner=owner, repo=repo, ref=ref, subdir=subdir)


def _gitlab_like(host: str, segments: list[str]) -> RepoRef:
    if "-" in segments:
        idx = segments.index("-")
        project, rest = segments[:idx], segments[idx + 1 :]
    else:
        project, rest = segments, []
    if len(project) < 2:
        raise RepoUrlError("The URL needs both a group and a project name")
    owners = [_check_name(s, "group") for s in project[:-1]]
    repo = _check_name(_strip_git(project[-1]), "project name")
    ref = subdir = ""
    if rest:
        if rest[0] in {"tree", "blob"} and len(rest) >= 2:
            ref = _check_ref(rest[1])
            tail = rest[2:-1] if rest[0] == "blob" else rest[2:]
            subdir = _check_subdir(tail)
        else:
            raise RepoUrlError("That URL does not point at a repository")
    return RepoRef(host=host, owner="/".join(owners), repo=repo, ref=ref, subdir=subdir)


_WIN_DRIVE = re.compile(r"^[A-Za-z]:/")


def _parse_file(url: str) -> RepoRef:
    parts = urlsplit(url)
    if parts.netloc not in {"", "localhost"}:
        raise RepoUrlError("file:// URLs must be absolute local paths")
    path = unquote(parts.path).rstrip("/")
    if _WIN_DRIVE.match(path.lstrip("/")):
        path = path.lstrip("/")  # file:///C:/Users/me/repo -> C:/Users/me/repo
    elif not path.startswith("/"):
        raise RepoUrlError("file:// URLs must be absolute local paths")
    if ".." in path.split("/"):
        raise RepoUrlError("file:// URLs must be absolute local paths")
    name = _strip_git(PurePosixPath(path).name) or "local"
    return RepoRef(
        host="local",
        owner="local",
        repo=slugify(name),
        scheme="file",
        local_path=path,
    )


def parse_repo_url(url: str, *, allow_file: bool = False) -> RepoRef:
    """Parse *url* into a :class:`RepoRef`, or raise :class:`RepoUrlError`.

    ``allow_file`` accepts ``file:///abs/path`` (tests only).
    """
    if not isinstance(url, str):
        raise RepoUrlError("The repository URL must be text")
    text = url.strip()
    if not text:
        raise RepoUrlError("No repository URL given")
    if len(text) > MAX_URL_LEN:
        raise RepoUrlError("The URL is too long")
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in text):
        raise RepoUrlError("The URL contains spaces or control characters")
    if text.startswith("-"):
        raise RepoUrlError("Invalid URL")
    lower = text.lower()

    if lower.startswith("file:"):
        if not allow_file:
            raise RepoUrlError("Local file: URLs are not allowed")
        return _parse_file(text)

    scp = _SCP_RE.match(text)
    if scp and "://" not in text:
        host = _check_host(scp.group("host"))
        if host not in SSH_HOSTS:
            raise RepoUrlError(
                f"SSH is only supported for {', '.join(sorted(SSH_HOSTS))}"
            )
        return _from_path(host, scp.group("path").split("/"))

    if _SHORTHAND_RE.match(text) and "." not in text.split("/")[0]:
        owner, repo = text.split("/")
        return _from_path(GITHUB, [owner, repo])

    if "://" not in text:
        first = text.split("/", 1)[0].lower()
        if "." in first and not first.startswith("."):
            text = f"https://{text}"
            lower = text.lower()
        else:
            raise RepoUrlError("Not a repository URL")

    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise RepoUrlError("Malformed URL") from exc
    scheme = parts.scheme.lower()
    if parts.username is not None or parts.password is not None:
        if not (scheme == "ssh" and parts.username == "git" and parts.password is None):
            raise RepoUrlError("URLs with credentials are not allowed")
    host = _check_host(parts.hostname or "")
    if scheme == "ssh":
        if host not in SSH_HOSTS:
            raise RepoUrlError(
                f"SSH is only supported for {', '.join(sorted(SSH_HOSTS))}"
            )
    elif scheme != "https":
        raise RepoUrlError(f"Unsupported URL scheme {scheme!r}; use https")
    if port not in (None, 443) and scheme == "https":
        raise RepoUrlError("Custom ports are not allowed")
    if "@" in parts.netloc.split("@", 1)[-1]:
        raise RepoUrlError("Malformed host")
    return _from_path(host, parts.path.split("/"))


__all__ = ["RepoRef", "RepoUrlError", "parse_repo_url", "slugify"]

# ruff: noqa: E501
from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kairo.extend.urls import RepoUrlError, parse_repo_url, slugify


@pytest.mark.parametrize(
    "url,owner,repo,ref,subdir",
    [
        ("https://github.com/o/r", "o", "r", "", ""),
        ("https://github.com/o/r.git", "o", "r", "", ""),
        ("https://github.com/o/r/", "o", "r", "", ""),
        ("https://github.com/o/r?tab=readme#x", "o", "r", "", ""),
        ("github.com/o/r", "o", "r", "", ""),
        ("o/r", "o", "r", "", ""),
        ("https://github.com/o/r/tree/main", "o", "r", "main", ""),
        ("https://github.com/o/r/tree/v1.2/pkg/sub", "o", "r", "v1.2", "pkg/sub"),
        ("https://github.com/o/r/blob/main/pkg/README.md", "o", "r", "main", "pkg"),
        ("https://github.com/o/r/issues", "o", "r", "", ""),
        ("git@github.com:o/r.git", "o", "r", "", ""),
        ("ssh://git@github.com/o/r.git", "o", "r", "", ""),
        ("HTTPS://GitHub.com/O/R", "O", "R", "", ""),
    ],
)
def test_github_forms(url: str, owner: str, repo: str, ref: str, subdir: str) -> None:
    got = parse_repo_url(url)
    assert (got.host, got.owner, got.repo, got.ref, got.subdir) == (
        "github.com",
        owner,
        repo,
        ref,
        subdir,
    )
    assert got.is_github
    assert got.clone_url == f"https://github.com/{owner}/{repo}.git"


def test_gitlab_and_other_hosts() -> None:
    gl = parse_repo_url("https://gitlab.com/group/sub/proj/-/tree/dev/tools")
    assert (gl.owner, gl.repo, gl.ref, gl.subdir) == (
        "group/sub",
        "proj",
        "dev",
        "tools",
    )
    assert gl.clone_url == "https://gitlab.com/group/sub/proj.git"
    gl2 = parse_repo_url("git@gitlab.com:group/proj.git")
    assert gl2.slug == "group/proj"
    other = parse_repo_url("https://codeberg.org/a/b.git")
    assert (other.host, other.slug) == ("codeberg.org", "a/b")
    with pytest.raises(RepoUrlError):
        parse_repo_url("https://codeberg.org/a/b/src/branch/main")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "file:///etc/passwd",
        "FILE:///tmp/repo",
        "http://github.com/o/r",
        "ftp://github.com/o/r",
        "ext::sh -c touch% /tmp/pwned",
        "https://user:pass@github.com/o/r",
        "https://token@github.com/o/r",
        "git@evil.example.com:o/r.git",
        "ssh://git@evil.example.com/o/r",
        "https://127.0.0.1/o/r",
        "https://[::1]/o/r",
        "https://localhost/o/r",
        "https://intranet/o/r",
        "https://github.com:8443/o/r",
        "https://github.com/o",
        "https://github.com/-o/r",
        "https://github.com/o/..",
        "https://github.com/o/r/tree/main/../../etc",
        "https://github.com/o/r/tree/main/a%2F..%2F..",
        "https://github.com/o/r/tree/-x",
        "https://github.com/o/r/settings",
        "https://github.com/o/r with space",
        "--upload-pack=evil",
        "-o/r",
        "notaurl",
        "https://x/" + "a" * 3000,
    ],
)
def test_rejects(url: str) -> None:
    with pytest.raises(RepoUrlError):
        parse_repo_url(url)


def test_file_urls_only_with_flag(tmp_path) -> None:  # noqa: ANN001
    url = (tmp_path / "my_repo.git").as_uri()
    with pytest.raises(RepoUrlError):
        parse_repo_url(url)
    ref = parse_repo_url(url, allow_file=True)
    assert ref.is_local and ref.repo == "my-repo"
    assert ref.clone_url == url.removesuffix("/")
    with pytest.raises(RepoUrlError):
        parse_repo_url("file://host/x", allow_file=True)
    with pytest.raises(RepoUrlError):
        parse_repo_url("file://relative", allow_file=True)


def test_names_and_canonical() -> None:
    a = parse_repo_url("https://github.com/Owner/My_Repo/tree/main/tools/cli")
    assert a.default_name() == "my-repo-cli"
    assert a.owner_qualified_name() == "owner-my-repo-cli"
    assert a.canonical == "https://github.com/owner/my_repo#tools/cli"
    assert (
        parse_repo_url("o/r").canonical
        == parse_repo_url("https://github.com/O/R.git").canonical
    )
    assert slugify("!!!") == "extension"
    assert len(slugify("x" * 200)) == 48


_name = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9_-]{0,20}", fullmatch=True)
_seg = st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,10}", fullmatch=True)


@given(owner=_name, repo=_name, ref=_seg, subdir=st.lists(_seg, max_size=3))
@settings(max_examples=150, deadline=None)
def test_roundtrip_property(owner: str, repo: str, ref: str, subdir: list[str]) -> None:
    sub = "/".join(subdir)
    tree = f"https://github.com/{owner}/{repo}/tree/{ref}" + (f"/{sub}" if sub else "")
    got = parse_repo_url(tree)
    assert (got.owner, got.repo, got.ref, got.subdir) == (owner, repo, ref, sub)
    for form in (
        f"https://github.com/{owner}/{repo}",
        f"https://github.com/{owner}/{repo}.git",
        f"git@github.com:{owner}/{repo}.git",
        f"{owner}/{repo}",
    ):
        plain = parse_repo_url(form)
        assert (plain.owner, plain.repo, plain.ref, plain.subdir) == (
            owner,
            repo,
            "",
            "",
        )


@given(st.text(max_size=200))
@settings(max_examples=300, deadline=None)
def test_arbitrary_text_is_safe(text: str) -> None:
    try:
        ref = parse_repo_url(text)
    except RepoUrlError:
        return
    assert ref.clone_url.startswith("https://")
    assert "@" not in ref.clone_url
    assert ".." not in ref.subdir.split("/")
    assert not ref.owner.startswith("-") and not ref.repo.startswith("-")
    assert not ref.is_local


def test_windows_drive_file_urls() -> None:
    ref = parse_repo_url("file:///C:/Users/me/tools/my_repo", allow_file=True)
    assert ref.local_path == "C:/Users/me/tools/my_repo"
    assert ref.clone_url == "file:///C:/Users/me/tools/my_repo"
    assert ref.repo == "my-repo"
    with pytest.raises(RepoUrlError):
        parse_repo_url("file:///C:/Users/../Windows", allow_file=True)

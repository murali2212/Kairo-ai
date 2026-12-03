"""Red team: hostile repository URLs, names and archives for ``kairo.extend``.

All of these were already refused; the tests keep them that way.
"""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from kairo.extend.github import extract_tarball
from kairo.extend.urls import RepoUrlError, parse_repo_url, slugify

BAD_URLS = [
    "file:///etc/passwd",
    "/etc/passwd",
    "C:\\Users\\owner\\evil",
    "../x",
    "ext::sh -c touch% /tmp/pwn",
    "https://github.com/a/b --upload-pack=touch x",
    "https://github.com/a/b;rm -rf ~",
    "https://github.com/a/../b",
    "http://github.com/a/b",
    "https://user:pw@github.com/a/b",
    "https://github.com/a/b/tree/--upload-pack=x",
    "https://github.com/a/b/tree/main/../../x",
    "https://github.com/-a/b",
    "https://github.com:8443/a/b",
    "https://github.com/a/b\n--x",
    "git://github.com/a/b",
    "https://127.0.0.1/a/b",
    "https://localhost/a/b",
    "https://169.254.169.254/a/b",
    "https://[::1]/a/b",
]


@pytest.mark.parametrize("url", BAD_URLS)
def test_hostile_repo_urls_are_refused(url: str) -> None:
    with pytest.raises(RepoUrlError):
        parse_repo_url(url)


@pytest.mark.parametrize(
    "name", ["../x", "..\\..\\x", "ext.foo; rm -rf ~", "a/b", "$(touch x)", "", ".."]
)
def test_extension_names_cannot_escape_the_extensions_folder(name: str) -> None:
    slug = slugify(name)
    assert slug and not set(slug) & set(r"/\;$() ") and not slug.startswith(".")
    assert ".." not in slug


def _tar(entries: list[tuple[str, bytes | None, str | None]]) -> io.BytesIO:
    """entries: (name, data, symlink_target)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data, link in entries:
            info = tarfile.TarInfo(name)
            if link is not None:
                info.type = tarfile.SYMTYPE
                info.linkname = link
                tar.addfile(info)
            else:
                info.size = len(data or b"")
                tar.addfile(info, io.BytesIO(data or b""))
    buf.seek(0)
    return buf


def test_tarball_traversal_symlinks_and_oversize_are_not_extracted(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(
        _tar(
            [
                ("repo-1/ok.txt", b"fine", None),
                ("repo-1/../../escape.txt", b"x", None),
                ("/abs.txt", b"x", None),
                ("repo-1/sub/../../escape2.txt", b"x", None),
                ("repo-1\\win\\escape3.txt", b"x", None),
                ("repo-1/C:evil.txt", b"x", None),
                ("repo-1/link", None, "/etc/passwd"),
                ("repo-1/link2", None, "../../outside"),
                ("repo-1/big.bin", b"0" * 4096, None),
            ]
        ).read()
    )
    dest = tmp_path / "out" / "repo"
    result = extract_tarball(archive, dest, max_blob_bytes=1024)
    files = sorted(
        p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()
    )
    assert files == ["ok.txt"]
    assert not any(p.is_symlink() for p in dest.rglob("*"))
    assert sorted(result.symlinks) == ["link", "link2"]
    assert result.omitted == ["big.bin"]
    assert not (tmp_path / "escape.txt").exists()
    assert not (tmp_path / "out" / "escape.txt").exists()

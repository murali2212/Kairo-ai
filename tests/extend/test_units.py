# ruff: noqa: E501
"""Unit tests: fake provider, GitHub tarball fallback, MCP config modes, runner."""

from __future__ import annotations

import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

from kairo.assistant.contracts import UNDO_ARG, Action
from kairo.extend import build_providers
from kairo.extend.fetch import SourceFetcher
from kairo.extend.github import FetchError, HttpxClient, extract_tarball, repo_metadata
from kairo.extend.registrations import register_mcp, registered_servers, unregister_mcp
from kairo.extend.runner import CommandResult, SubprocessRunner, redact
from kairo.extend.store import ExtendPaths, LockBusy, extension_lock
from kairo.extend.urls import parse_repo_url

SHA = "a" * 40


@pytest.mark.asyncio
async def test_fake_provider_roundtrip() -> None:
    (fake,) = build_providers(fake=True)
    assert [s.name for s in fake.specs()] == [
        "extend.inspect_repo",
        "extend.install_repo",
        "extend.list",
        "extend.remove",
    ]
    assert (await fake.run(Action("extend.inspect_repo", {"url": "o/r"}))).ok
    res = await fake.run(
        Action("extend.install_repo", {"url": "https://github.com/o/r"})
    )
    assert res.ok and fake.list_capabilities()[0].tools == ["ext.r.run"]
    assert (
        await fake.run(Action("extend.list"))
    ).message == "You have 1 extension(s): r."
    rm = await fake.run(Action("extend.remove", {"name": "r"}))
    assert rm.ok and fake.installed == {}
    assert (await fake.run(Action("extend.remove", {UNDO_ARG: rm.undo.data}))).ok
    assert (await fake.run(Action("extend.install_repo", {UNDO_ARG: res.undo.data}))).ok
    assert (
        await fake.run(Action("extend.list"))
    ).message == "You have no extensions installed."
    assert not (await fake.run(Action("extend.remove", {"name": "x"}))).ok
    assert not (await fake.run(Action("extend.install_repo", {"url": "file:///x"}))).ok
    assert not (await fake.run(Action("extend.other"))).ok


def _tarball(
    entries: dict[str, bytes | None], links: dict[str, str] | None = None
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
                continue
            info.size = len(data)
            info.mode = 0o755 if name.endswith(".sh") else 0o644
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buf.getvalue()


class FakeHttp:
    def __init__(self, archive: bytes, meta: dict | None = None) -> None:
        self.archive, self.meta, self.calls = archive, meta, []

    def get_json(self, url: str, *, timeout: float):  # noqa: ANN201
        self.calls.append(url)
        if "/commits/" in url:
            return {"sha": SHA}
        if self.meta is None:
            raise FetchError("no metadata")
        return self.meta

    def download(self, url: str, dest: Path, *, max_bytes: int, timeout: float) -> None:
        self.calls.append(url)
        dest.write_bytes(self.archive)


class NoGit:
    def run(self, argv, **kw):  # noqa: ANN001, ANN201
        return CommandResult(tuple(argv), 127, "", "git: not found")


def test_tarball_fallback_is_safe(tmp_path: Path) -> None:
    archive = _tarball(
        {
            "o-r-abc/": None,
            "o-r-abc/README.md": b"# R\n\nA repository fetched as a tarball fallback.\n",
            "o-r-abc/run.sh": b"echo hi\n",
            "o-r-abc/../escape.txt": b"no",
            "/abs.txt": b"no",
            "o-r-abc/big.bin": b"x" * 2000,
        },
        links={"o-r-abc/link": "/etc/passwd"},
    )
    http = FakeHttp(
        archive, {"archived": True, "license": {"spdx_id": "MIT"}, "pushed_at": "x"}
    )
    fetcher = SourceFetcher(tmp_path / "cache", NoGit(), http=http, max_blob_bytes=1000)
    src = fetcher.fetch(parse_repo_url("o/r"))
    assert (src.commit, src.method, src.archived, src.api_license) == (
        SHA,
        "tarball",
        True,
        "MIT",
    )
    assert sorted(p.name for p in src.tree.iterdir()) == ["README.md", "run.sh"]
    assert src.omitted == ["big.bin"] and src.symlinks == ["link"]
    assert not (tmp_path / "cache" / "escape.txt").exists()
    if sys.platform != "win32":
        assert (src.tree / "run.sh").stat().st_mode & 0o100
    # cached by SHA afterwards
    again = fetcher.fetch(parse_repo_url(f"https://github.com/o/r/tree/{SHA}"))
    assert again.method == "cache" and again.tree == src.tree
    # non-GitHub hosts get no fallback; local repos are refused without the test flag
    with pytest.raises(FetchError, match="git is not installed"):
        fetcher.fetch(parse_repo_url("https://gitlab.com/a/b"))
    with pytest.raises(FetchError):
        fetcher.fetch(parse_repo_url(tmp_path.as_uri(), allow_file=True))


def test_tarball_fallback_errors(tmp_path: Path) -> None:
    bad = FakeHttp(b"not a tarball")
    fetcher = SourceFetcher(tmp_path / "c", NoGit(), http=bad)
    with pytest.raises(FetchError, match="tarball fallback"):
        fetcher.fetch(parse_repo_url("o/r"))
    with pytest.raises(FetchError):
        repo_metadata(
            type("H", (), {"get_json": lambda self, u, timeout: []})(),
            parse_repo_url("o/r"),
        )
    meta = repo_metadata(
        type(
            "H",
            (),
            {
                "get_json": lambda self, u, timeout: {
                    "license": {"spdx_id": "NOASSERTION"},
                    "size": 3,
                }
            },
        )(),
        parse_repo_url("o/r"),
    )
    assert meta.license == "" and meta.size_kb == 3
    assert (
        extract_tarball(
            _write(tmp_path / "e.tgz", _tarball({"top/": None})),
            tmp_path / "out",
            max_blob_bytes=10,
        ).omitted
        == []
    )
    assert HttpxClient.headers["User-Agent"] == "kairo-extend"


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


SERVER = {"name": "ext-a", "command": "/bin/a", "args": ["--x"]}


def test_mcp_config_modes(tmp_path: Path) -> None:
    paths = ExtendPaths(tmp_path)
    # inline JSON keeps the user's own servers
    (tmp_path / "config.toml").write_text(
        '[tools.mcp]\nenabled = true\nservers = \'[{"name": "mine", "command": "x"}]\'\n'
    )
    assert register_mcp(paths, "a", SERVER) == {"mode": "inline"}
    assert [s["name"] for s in registered_servers(paths)] == ["mine", "ext-a"]
    assert register_mcp(paths, "a", SERVER) == {"mode": "inline"}  # idempotent
    assert [s["name"] for s in registered_servers(paths)] == ["mine", "ext-a"]
    assert unregister_mcp(paths, "a") is True
    assert [s["name"] for s in registered_servers(paths)] == ["mine"]
    assert unregister_mcp(paths, "a") is False
    # an existing JSON file is appended to and left in place
    (tmp_path / "servers.json").write_text(json.dumps({"name": "mine", "command": "x"}))
    (tmp_path / "config.toml").write_text('[tools.mcp]\nservers = "servers.json"\n')
    assert register_mcp(paths, "a", SERVER)["mode"] == "file"
    assert [s["name"] for s in registered_servers(paths)] == ["mine", "ext-a"]
    assert unregister_mcp(paths, "a")
    assert json.loads((tmp_path / "servers.json").read_text()) == [
        {"name": "mine", "command": "x"}
    ]
    assert 'servers = "servers.json"' in (tmp_path / "config.toml").read_text()
    # no config at all
    (tmp_path / "config.toml").unlink()
    assert unregister_mcp(paths, "a") is False
    assert register_mcp(paths, "a", SERVER)["mode"] == "pointer_added"
    assert registered_servers(paths)[0]["kairo_extension"] == "a"
    assert unregister_mcp(paths, "a") and not paths.mcp_file.exists()


def test_skills_root_from_config(tmp_path: Path) -> None:
    paths = ExtendPaths(tmp_path)
    assert paths.skills_root() == tmp_path / "skills"
    (tmp_path / "config.toml").write_text(
        # TOML literal string: Windows backslashes need no escaping
        f"[skills]\nskills_dir = '{tmp_path}/my-skills'\n"
    )
    assert paths.skills_root() == tmp_path / "my-skills"


def test_lock_busy(tmp_path: Path) -> None:
    paths = ExtendPaths(tmp_path)
    import threading

    entered, release = threading.Event(), threading.Event()

    def hold() -> None:
        with extension_lock(paths, "x"):
            entered.set()
            release.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    entered.wait(5)
    with pytest.raises(LockBusy):
        with extension_lock(paths, "x", timeout=0.1):
            pass
    release.set()
    t.join()
    with extension_lock(paths, "x", timeout=0.1):
        pass


def test_runner_env_timeout_and_redaction(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "x" * 30)
    runner = SubprocessRunner()
    py = sys.executable
    env = runner.run(
        [py, "-c", "import os; print(os.environ.get('OPENAI_API_KEY', 'absent'))"]
    )
    assert env.ok and env.stdout.strip() == "absent"
    leak = runner.run(
        [py, "-c", "print('key sk-' + 'y'*30 + ' https://u:p@h/x TOKEN=abc')"]
    )
    assert (
        "yyyy" not in leak.stdout
        and "u:p@" not in leak.stdout
        and "abc" not in leak.stdout
    )
    slow = runner.run([py, "-c", "import time; time.sleep(30)"], timeout=0.5)
    assert (
        slow.timed_out
        and not slow.ok
        and slow.summary() == "timed out"
        and slow.elapsed_s < 10
    )
    missing = runner.run(["definitely-not-a-command-xyz"])
    assert missing.returncode == 127 and not missing.ok
    piped = runner.run(
        [py, "-c", "import sys; print(sys.stdin.read().upper())"],
        stdin="hi",
        cwd=tmp_path,
    )
    assert piped.stdout.strip() == "HI"
    assert redact("") == "" and CommandResult(("x",), 2).summary() == "exit code 2"
    with pytest.raises(ValueError):
        runner.run([])


def test_resolve_exe_searches_path_for_bare_names(tmp_path: Path) -> None:
    import os
    import stat

    from kairo.extend.runner import resolve_exe

    tool = tmp_path / "fakenpm"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    env = {"PATH": str(tmp_path)}
    if os.name != "nt":  # on Windows the PATHEXT lookup needs a real extension
        assert resolve_exe("fakenpm", env) == str(tool)
    assert resolve_exe(str(tool), env) == str(tool)  # explicit paths untouched
    assert resolve_exe("no-such-tool-xyz", env) == "no-such-tool-xyz"

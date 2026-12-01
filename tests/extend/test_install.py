# ruff: noqa: E501
"""Real installs of fixture repos into a temporary Kairo home (offline)."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from kairo.assistant.contracts import UNDO_ARG, Action, RiskLevel
from kairo.extend import list_capabilities
from kairo.extend.provider import CHANGED_TOPIC
from kairo.extend.registrations import registered_servers
from kairo.extend.runner import CommandResult, SubprocessRunner

from .conftest import (
    HAS_NPM,
    NODE_POSTINSTALL,
    PY_CLI,
    PY_MCP,
    SKILLS_REPO,
    head_sha,
    needs_git,
    needs_uv,
    venv_exe,
)


class FailingRunner(SubprocessRunner):
    """Real runner that fails any command containing *needle*."""

    def __init__(self, needle: str) -> None:
        super().__init__()
        self.needle = needle

    def run(self, argv, **kw):  # noqa: ANN001, ANN201
        if self.needle in argv:
            return CommandResult(tuple(argv), 1, "", "injected failure")
        return super().run(argv, **kw)


async def install(provider, url: str, **args):  # noqa: ANN001, ANN201
    return await provider.run(Action("extend.install_repo", {"url": url, **args}))


@needs_uv
@pytest.mark.asyncio
async def test_python_cli_install_run_list_remove_undo(
    make_providers, repo_factory, home: Path
) -> None:
    events: list[tuple[str, dict]] = []
    ext, tools = make_providers(publish=lambda t, p: events.append((t, p)))
    url = repo_factory("hello-cli", PY_CLI)
    res = await install(ext, url)
    assert res.ok, res.message
    assert (
        res.message
        == "Done. hello-cli is installed. I can now use the command hello-cli."
    )
    target = home / "extensions" / "hello-cli"
    assert (target / "venv" / "bin" / "hello-cli").exists()
    cfg = (target / "venv" / "pyvenv.cfg").read_text()
    assert "include-system-site-packages = false" in cfg
    record = json.loads((target / "extension.json").read_text())
    assert record["commit"] == head_sha(url)
    assert record["license"] == "MIT"
    assert record["source"]["url"] == url
    assert record["installed_paths"] == [str(target)]
    assert record["registrations"][0]["kind"] == "command"
    assert Path(record["log"]).exists()
    assert events and events[-1][0] == CHANGED_TOPIC
    # use it: the command wrapper tool is L2 and runs the console script
    spec = {s.name: s for s in tools.specs()}["ext.hello-cli.run"]
    assert spec.risk == RiskLevel.L2
    ran = await tools.run(Action("ext.hello-cli.run", {"args": ["kairo", "world"]}))
    assert ran.ok and ran.message == "hello kairo world"
    caps = list_capabilities(home)
    assert [(c.name, c.commands, c.tools) for c in caps] == [
        ("hello-cli", ["hello-cli"], ["ext.hello-cli.run"])
    ]
    # idempotent re-install
    again = await install(ext, url)
    assert again.ok and again.output["already_installed"] and again.undo is None
    listed = await ext.run(Action("extend.list"))
    assert listed.message == "You have 1 extension: hello-cli."
    # remove, then undo (reinstall from the cached SHA)
    removed = await ext.run(Action("extend.remove", {"name": "hello-cli"}))
    assert removed.ok and removed.verified and not target.exists()
    assert (await ext.run(Action("extend.list"))).output["extensions"] == []
    gone = await tools.run(Action("ext.hello-cli.run", {}))
    assert not gone.ok
    undo = await ext.run(Action(removed.undo.tool, {UNDO_ARG: removed.undo.data}))
    assert undo.ok, undo.message
    assert json.loads((target / "extension.json").read_text())["commit"] == head_sha(
        url
    )
    # undo the install itself
    undo2 = await ext.run(Action(res.undo.tool, {UNDO_ARG: res.undo.data}))
    assert undo2.ok and not target.exists()


@needs_uv
@pytest.mark.asyncio
async def test_rollback_on_failure_and_on_upgrade(
    make_providers, repo_factory, home: Path
) -> None:
    url = repo_factory("hello-cli", PY_CLI)
    ext, _ = make_providers(runner=FailingRunner("pip"))
    res = await install(ext, url)
    assert (
        not res.ok and "undid it" in res.message and "injected failure" in res.message
    )
    assert not (home / "extensions" / "hello-cli").exists()
    assert Path(res.output["log"]).exists()  # failure log is kept
    # a good install, then a failing forced upgrade restores the old one
    good, _ = make_providers()
    assert (await install(good, url)).ok
    before = (home / "extensions/hello-cli/extension.json").read_text()
    bad = await install(ext, url, force=True)
    assert not bad.ok
    assert (home / "extensions/hello-cli/extension.json").read_text() == before
    assert venv_exe(home / "extensions/hello-cli/venv", "hello-cli").exists()
    assert not any((home / "extensions" / ".trash").iterdir())


@needs_uv
@pytest.mark.asyncio
async def test_concurrent_installs_are_serialised(
    make_providers, repo_factory, home: Path
) -> None:
    url = repo_factory("hello-cli", PY_CLI)
    ext, _ = make_providers()
    results = []

    def work() -> None:
        results.append(ext.installer.install(url))

    threads = [threading.Thread(target=work) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r.ok for r in results), [r.message for r in results]
    assert sorted(r.already_installed for r in results) == [False, True]


@needs_uv
@pytest.mark.asyncio
async def test_mcp_server_install_verify_and_call(
    make_providers, repo_factory, home: Path
) -> None:
    from kairo.core.config import MCPConfig
    from kairo.mcp.loader import load_mcp_tools_from_config

    (home / "config.toml").write_text('[general]\nname = "Kairo"\n')
    ext, tools = make_providers()
    url = repo_factory("echo-mcp", PY_MCP)
    res = await install(ext, url)
    assert res.ok, res.message
    assert (
        res.message
        == "Done. echo-mcp is installed. I can now use 2 new tools: echo, shout."
    )
    caps = res.output["capabilities"]
    assert caps["mcp_server"] == "ext-echo-mcp"
    assert caps["tools"] == ["ext.echo-mcp.echo", "ext.echo-mcp.shout"]
    # registered in the platform config, resolvable and loadable by the platform loader
    config = (home / "config.toml").read_text()
    assert '[general]\nname = "Kairo"' in config
    assert 'servers = "extensions/mcp_servers.json"' in config
    servers = registered_servers(ext.paths)
    assert [s["name"] for s in servers] == ["ext-echo-mcp"]
    loaded, clients = load_mcp_tools_from_config(
        MCPConfig(enabled=True, servers="extensions/mcp_servers.json"), config_dir=home
    )
    try:
        assert sorted(t.spec.name for t in loaded) == ["echo", "shout"]
    finally:
        for c in clients:
            c.close()
    # Kairo can call the MCP tool directly as an L2 action
    spec = {s.name: s for s in tools.specs()}["ext.echo-mcp.echo"]
    assert spec.risk == RiskLevel.L2 and "text" in spec.params
    out = await tools.run(Action("ext.echo-mcp.echo", {"text": "hi"}))
    tools.close()
    assert out.ok and out.message == "echo: hi"
    # remove unregisters exactly what was added
    assert (await ext.run(Action("extend.remove", {"name": "echo-mcp"}))).ok
    assert registered_servers(ext.paths) == []
    after = (home / "config.toml").read_text()
    assert "servers" not in after and after.startswith('[general]\nname = "Kairo"')
    assert not ext.paths.mcp_file.exists()


@needs_uv
@pytest.mark.asyncio
async def test_mcp_verify_failure_rolls_back(
    make_providers, repo_factory, home: Path
) -> None:
    broken = dict(PY_MCP)
    broken["echo_mcp/__init__.py"] = "import sys\n\ndef main():\n    sys.exit(3)\n"
    ext, _ = make_providers()
    res = await install(ext, repo_factory("echo-mcp", broken))
    assert not res.ok and "MCP server" in res.message
    assert not (home / "extensions" / "echo-mcp").exists()
    assert registered_servers(ext.paths) == []


@needs_git
@pytest.mark.asyncio
async def test_skills_install_visible_to_platform(
    make_providers, repo_factory, home: Path
) -> None:
    from kairo.skills.loader import discover_skills

    ext, _ = make_providers()
    res = await install(ext, repo_factory("writing-skills", SKILLS_REPO))
    assert res.ok, res.message
    assert (
        res.message
        == "Done. writing-skills is installed. I can now use 2 skills: proofread, summarize."
    )
    names = sorted(m.name for m in discover_skills(home / "skills"))
    assert names == ["proofread", "summarize"]
    assert (home / "skills/ext-writing-skills/proofread/references/style.md").exists()
    assert (await ext.run(Action("extend.remove", {"name": "writing-skills"}))).ok
    assert discover_skills(home / "skills") == []


@needs_git
@pytest.mark.skipif(not HAS_NPM, reason="npm not installed")
@pytest.mark.asyncio
async def test_node_install_ignores_scripts(
    make_providers, repo_factory, home: Path, tmp_path
) -> None:
    ext, tools = make_providers()
    res = await install(ext, repo_factory("node-tool", NODE_POSTINSTALL))
    assert res.ok, res.message
    assert not list(tmp_path.rglob("PWNED"))
    ran = await tools.run(Action("ext.node-tool.run", {"args": "kairo"}))
    assert ran.ok and ran.message == "node tool says kairo"


@needs_git
@pytest.mark.asyncio
async def test_install_errors(make_providers, repo_factory, home: Path) -> None:
    ext, tools = make_providers()
    url = repo_factory(
        "docs-only", {"README.md": "# Docs\n\nJust some documentation here.\n"}
    )
    res = await install(ext, url)
    assert not res.ok and res.message.startswith("I can't install it.")
    mismatch = await install(ext, url, commit="0" * 40)
    assert not mismatch.ok and "changed since I inspected" in mismatch.message
    missing = await ext.run(Action("extend.remove", {"name": "nope"}))
    assert not missing.ok and missing.error == "not installed"
    assert not (await ext.run(Action("extend.bogus"))).ok
    assert not (await tools.run(Action("ext.nope.run"))).ok
    assert not (await tools.run(Action("weird"))).ok
    no_cache = await ext.run(
        Action(
            "extend.remove",
            {
                UNDO_ARG: {
                    "record": {"name": "x", "source": {"url": url}, "commit": "f" * 40}
                }
            },
        )
    )
    assert not no_cache.ok and "copy is gone" in no_cache.message

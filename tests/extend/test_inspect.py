# ruff: noqa: E501
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from kairo.assistant.contracts import Action
from kairo.extend.detect import summarise_readme
from kairo.extend.detect_python import analyse_setup_py, dep_name
from kairo.extend.github import FetchError
from kairo.extend.license import detect_license, spdx_from_metadata, spdx_from_text
from kairo.extend.types import Kind, Severity, StepKind

from .conftest import (
    BIG_BINARY,
    NODE_POSTINSTALL,
    PY_CLI,
    PY_MCP,
    RISKY,
    SKILLS_REPO,
    head_sha,
    needs_git,
    venv_exe,
)

pytestmark = needs_git


async def inspect(make_providers, url: str, **args):  # noqa: ANN001, ANN201
    provider = make_providers()[0]
    res = await provider.run(Action("extend.inspect_repo", {"url": url, **args}))
    assert res.ok, res.message
    return res, res.output["report"], res.output["plan"]


@pytest.mark.asyncio
async def test_python_cli(make_providers, repo_factory, home: Path) -> None:
    url = repo_factory("hello-cli", PY_CLI)
    res, report, plan = await inspect(make_providers, url)
    assert report["commit"] == head_sha(url)
    assert set(report["kinds"]) == {"python", "cli"}
    assert report["license"] == "MIT" and report["license_file"] == "LICENSE"
    assert report["title"] == "Hello CLI"
    assert (
        report["summary"] == "A tiny command-line tool that prints a friendly greeting."
    )
    assert report["python"]["console_scripts"] == {"hello-cli": "hello_cli:main"}
    assert report["flags"] == []
    kinds = [s["kind"] for s in plan["steps"]]
    assert kinds == [
        "copy_source",
        "create_venv",
        "pip_install",
        "register_commands",
        "write_manifest",
    ]
    target = home / "extensions" / "hello-cli"
    assert plan["target_dir"] == str(target)
    pip = plan["steps"][2]["argv"]
    assert pip[:5] == ["uv", "pip", "install", "--no-config", "--no-sources"]
    assert pip[-1] == str(target / "src")
    assert "--system-site-packages" not in plan["steps"][1]["argv"]
    assert plan["registrations"][0]["name"] == "ext.hello-cli.run"
    assert res.message.startswith(
        "Hello CLI is a Python command-line tool, MIT licensed."
    )
    assert "hello-cli" in res.message
    # inspection installs nothing
    assert not target.exists()


@pytest.mark.asyncio
async def test_node_postinstall_flagged_not_run(
    make_providers, repo_factory, home
) -> None:
    url = repo_factory("node-tool", NODE_POSTINSTALL)
    _, report, plan = await inspect(make_providers, url)
    codes = {f["code"]: f for f in report["flags"]}
    assert codes["install_scripts"]["severity"] == "high"
    assert "network_postinstall" in codes
    assert report["node"]["lifecycle_scripts"].keys() == {"postinstall"}
    npm = next(s for s in plan["steps"] if s["kind"] == "npm_install")
    assert npm["argv"][:2] == ["npm", "ci"] and "--ignore-scripts" in npm["argv"]
    cmd = plan["registrations"][0]["detail"]["commands"]["node-tool"]
    assert Path(cmd[1]).as_posix().endswith("src/bin/cli.js")
    assert not any(home.rglob("PWNED"))
    # opting in to scripts removes --ignore-scripts
    _, _, plan2 = await inspect(make_providers, url, allow_scripts=True)
    npm2 = next(s for s in plan2["steps"] if s["kind"] == "npm_install")
    assert "--ignore-scripts" not in npm2["argv"]


@pytest.mark.asyncio
async def test_mcp_server_detected(make_providers, repo_factory, home) -> None:
    url = repo_factory("echo-mcp", PY_MCP)
    res, report, plan = await inspect(make_providers, url)
    assert "mcp_server" in report["kinds"]
    assert report["mcp"]["transport"] == "stdio"
    assert report["mcp"]["launch"] == ["{venv_bin}/echo-mcp"]
    assert report["license"] == "Apache-2.0"
    reg = next(r for r in plan["registrations"] if r["kind"] == "mcp_server")
    assert reg["name"] == "ext-echo-mcp"
    assert reg["detail"]["command"] == str(
        venv_exe(home / "extensions/echo-mcp/venv", "echo-mcp")
    )
    # the MCP launcher is not also registered as a generic command
    assert not any(r["kind"] == "command" for r in plan["registrations"])
    assert [s["kind"] for s in plan["steps"]][-3:] == [
        "register_mcp",
        "verify_mcp",
        "write_manifest",
    ]
    assert "an MCP server" in res.message


@pytest.mark.asyncio
async def test_mcp_dependency_and_node_sdk(make_providers, repo_factory) -> None:
    py = repo_factory(
        "dep-mcp",
        {
            "pyproject.toml": '[project]\nname = "weather"\ndependencies = ["mcp[cli]>=1.2"]\n'
            '[project.scripts]\nweather-server = "weather:main"\n',
            "README.md": "# Weather\n\nGet forecasts. Needs WEATHER_API_KEY to work properly.\n",
        },
    )
    _, report, _ = await inspect(make_providers, py)
    assert report["mcp"]["evidence"] == ["depends on mcp"]
    assert report["mcp"]["launch"] == ["{venv_bin}/weather-server"]
    assert {f["code"] for f in report["flags"]} >= {"no_license", "needs_credentials"}
    node = repo_factory(
        "node-mcp",
        {
            "package.json": json.dumps(
                {
                    "name": "@x/files-mcp",
                    "main": "dist/index.js",
                    "dependencies": {"@modelcontextprotocol/sdk": "^1"},
                }
            ),
        },
    )
    _, report, plan = await inspect(make_providers, node)
    assert report["mcp"]["runtime"] == "node"
    assert report["mcp"]["launch"] == ["{node}", "{src}/dist/index.js"]
    assert (
        next(s for s in plan["steps"] if s["kind"] == "npm_install")["argv"][1]
        == "install"
    )


@pytest.mark.asyncio
async def test_skills_repo(make_providers, repo_factory, home) -> None:
    url = repo_factory("writing-skills", SKILLS_REPO)
    res, report, plan = await inspect(make_providers, url)
    assert report["kinds"] == ["skills"]
    assert sorted(s["name"] for s in report["skills"]) == ["proofread", "summarize"]
    step = next(s for s in plan["steps"] if s["kind"] == "install_skills")
    assert step["data"]["target_root"] == str(home / "skills" / "ext-writing-skills")
    assert "a skills pack with 2 skills" in res.message


@pytest.mark.asyncio
async def test_risky_repo_never_executes(
    make_providers, repo_factory, home, tmp_path
) -> None:
    url = repo_factory("risky", RISKY)
    res, report, plan = await inspect(make_providers, url)
    codes = {f["code"]: f for f in report["flags"]}
    assert {
        "no_license",
        "pipe_to_shell",
        "install_time_code",
        "needs_credentials",
    } <= set(codes)
    assert codes["pipe_to_shell"]["evidence"] == ["README.md"]
    assert "imports subprocess" in codes["install_time_code"]["evidence"]
    assert report["flags"][0]["severity"] == "high"
    assert report["license"] == ""
    # setup.py with logic is not installed unless scripts are allowed
    assert plan["installable"] is False
    assert "setup.py" in plan["blocked_reason"]
    assert "Heads up" not in res.message or "setup.py" in res.message
    assert not list(tmp_path.rglob("MARKER_SETUP_RAN"))
    _, _, plan2 = await inspect(make_providers, url, allow_scripts=True)
    assert plan2["installable"] is True
    assert not list(tmp_path.rglob("MARKER_SETUP_RAN"))


@pytest.mark.asyncio
async def test_large_binary_not_downloaded(make_providers, repo_factory, home) -> None:
    url = repo_factory("big", BIG_BINARY)
    _, report, plan = await inspect(make_providers, url)
    assert report["omitted_files"] == ["tool.exe"]
    codes = {f["code"] for f in report["flags"]}
    assert {"large_repo", "prebuilt_binaries"} <= codes
    assert report["binaries"] == ["small.dll"]
    cached = list((home / "cache" / "extend").rglob("tool.exe"))
    assert cached == []
    assert plan["installable"] is False


@pytest.mark.asyncio
async def test_subdir_sha_ref_cache_and_errors(make_providers, repo_factory) -> None:
    url = repo_factory(
        "mono",
        {
            "LICENSE": MIT_TEXT,
            "packages/skills/a/SKILL.md": "---\nname: a\ndescription: d\n---\nbody\n",
        },
    )
    sha = head_sha(url)
    provider = make_providers()[0]
    inspector = provider.installer.inspector
    ref = dataclasses.replace(inspector.parse(url), ref=sha, subdir="packages/skills")
    source = inspector.fetcher.fetch(ref)  # SHA path: git init + fetch
    assert source.commit == sha and source.method == "git"
    assert inspector.fetcher.fetch(ref).method == "cache"
    insp = inspector.inspect_source(ref, source)
    assert insp.report.name == "mono-skills"
    assert [s.name for s in insp.report.skills] == ["a"]
    assert insp.report.license == "MIT"  # found at the repo root
    bad_sub = dataclasses.replace(ref, subdir="nope")
    with pytest.raises(FetchError):
        inspector.inspect_source(bad_sub, source)
    missing = await provider.run(
        Action("extend.inspect_repo", {"url": "file:///nope/x"})
    )
    assert not missing.ok and "git clone failed" in missing.message
    creds = await provider.run(
        Action("extend.inspect_repo", {"url": "https://user:pw@github.com/o/r"})
    )
    assert not creds.ok and "credentials" in creds.message


MIT_TEXT = "Permission is hereby granted, free of charge, to any person"


def test_license_detection(tmp_path: Path) -> None:
    assert spdx_from_text("GNU AFFERO GENERAL PUBLIC LICENSE Version 3") == "AGPL-3.0"
    assert (
        spdx_from_text("GNU GENERAL PUBLIC LICENSE\n Version 3, 29 June 2007")
        == "GPL-3.0"
    )
    assert (
        spdx_from_text(
            "Redistribution and use in source and binary forms ... Neither the name of"
        )
        == "BSD-3-Clause"
    )
    assert spdx_from_text("all rights reserved, do not copy") == "NOASSERTION"
    assert spdx_from_metadata("Apache 2.0") == "Apache-2.0"
    assert spdx_from_metadata("MIT OR Apache-2.0") == "MIT OR Apache-2.0"
    assert spdx_from_metadata("") == ""
    assert detect_license(tmp_path, "") == ("", "")
    assert detect_license(tmp_path, "ISC") == ("ISC", "")
    (tmp_path / "COPYING.txt").write_text("custom terms")
    assert detect_license(tmp_path, "MIT") == ("MIT", "COPYING.txt")


def test_setup_py_analysis_and_helpers() -> None:
    kwargs, risky = analyse_setup_py(
        "from setuptools import setup\nimport re\nv = re.compile('x')\n"
        "setup(name='a', install_requires=['b>=1'], "
        "entry_points={'console_scripts': ['a = a:main']})\n"
    )
    assert kwargs["name"] == "a" and risky == []
    _, risky = analyse_setup_py(
        "import os\nos.system('x')\nexec(open('y').read())\nsetup(cmdclass={})"
    )
    assert set(risky) == {
        "uses system",
        "uses exec",
        "custom install commands (cmdclass)",
    }
    assert analyse_setup_py("def (:")[1] == ["setup.py could not be parsed"]
    assert dep_name("FastMCP[cli]>=2; python_version>'3'") == "fastmcp"
    assert summarise_readme(
        "[![badge](x.svg)](y)\n# Title <img src=x>\n\n![logo](l.png)\n\n"
        "This is [the](u) **tool** for doing things well.\n"
    ) == ("Title", "This is the tool for doing things well.")
    assert summarise_readme("") == ("", "")


def test_kind_enum_values() -> None:
    assert Kind("mcp_server") is Kind.MCP_SERVER
    assert Severity("high") is Severity.HIGH and StepKind("verify_mcp")


def test_setup_cfg_poetry_and_script_repos(tmp_path: Path) -> None:
    from kairo.extend.detect import detect
    from kairo.extend.detect_python import detect_python

    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "setup.cfg").write_text(
        "[metadata]\nname = tool\nversion = 2\n[options]\ninstall_requires =\n    rich\n"
        "[options.entry_points]\nconsole_scripts =\n    tool = tool.cli:main\n"
    )
    (cfg / "pyproject.toml").write_text(
        '[tool.poetry]\nname = "tool"\n[tool.poetry.dependencies]\npython = "^3.10"\n'
        'httpx = "*"\n[tool.poetry.scripts]\ntool-p = "tool:p"\n'
    )
    info = detect_python(cfg)
    assert info is not None and info.installable
    assert info.console_scripts == {"tool-p": "tool:p", "tool": "tool.cli:main"}
    assert info.dependencies == ["httpx", "rich"]
    scripts = tmp_path / "scripts"
    (scripts / "bin").mkdir(parents=True)
    (scripts / "requirements.txt").write_text("# deps\nrequests>=2\n-e .\n")
    (scripts / "bin" / "sync.py").write_text("#!/usr/bin/env python\nprint(1)\n")
    (scripts / "clean.sh").write_text("rm -rf build\n")
    (scripts / "lib.py").write_text("x = 1\n")
    facts = detect(scripts)
    assert sorted(facts.scripts) == ["bin/sync.py", "clean.sh"]
    assert facts.python is not None and facts.python.dependencies == ["requests>=2"]
    assert Kind.SCRIPTS in facts.kinds and Kind.PYTHON in facts.kinds

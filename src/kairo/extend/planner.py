"""Turn a :class:`RepoReport` into an explicit, ordered :class:`InstallPlan`.

Every command in the plan is concrete (absolute paths, exact flags), so what
the owner confirms is exactly what the installer runs.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kairo.extend.types import (
    InstallPlan,
    Kind,
    PlanStep,
    Registration,
    RepoReport,
    Severity,
    StepKind,
)
from kairo.extend.urls import slugify

MCP_VERIFY_TIMEOUT_S = 20.0


@dataclass(slots=True)
class PlanOptions:
    """Machine-specific settings for plan commands."""

    uv: str = "uv"
    npm: str = "npm"
    node: str = ""  # resolved at plan time when empty
    python: str = ""  # interpreter for new venvs (default: Kairo's own)
    pip_args: list[str] = field(default_factory=list)  # e.g. --offline, --find-links
    npm_args: list[str] = field(default_factory=list)
    mcp_verify_timeout: float = MCP_VERIFY_TIMEOUT_S
    windows: bool = sys.platform == "win32"


def venv_bin(venv: Path, windows: bool) -> Path:
    return venv / ("Scripts" if windows else "bin")


def venv_python(venv: Path, windows: bool) -> Path:
    return venv_bin(venv, windows) / ("python.exe" if windows else "python")


def _python_request(requires: str, opts: PlanOptions) -> str:
    """Kairo's interpreter if it satisfies ``requires-python``, else the spec."""
    default = opts.python or sys.executable
    if not requires:
        return default
    try:
        from packaging.specifiers import SpecifierSet

        if f"{sys.version_info.major}.{sys.version_info.minor}" in SpecifierSet(
            requires
        ):
            return default
    except Exception:  # noqa: BLE001 - malformed spec: let uv decide
        return default
    return requires


def _kind_phrase(report: RepoReport) -> str:
    parts = []
    if report.has(Kind.MCP_SERVER):
        parts.append("an MCP server")
    if report.has(Kind.SKILLS):
        n = len(report.skills)
        parts.append(f"a skills pack with {n} skill{'s' if n != 1 else ''}")
    if report.has(Kind.CLI) and not report.has(Kind.MCP_SERVER):
        lang = "Python" if report.has(Kind.PYTHON) else "Node"
        parts.append(f"a {lang} command-line tool")
    if not parts and report.has(Kind.SCRIPTS):
        parts.append("a set of scripts")
    if not parts and report.has(Kind.DOCKER):
        parts.append("a Docker project")
    if not parts and report.has(Kind.PYTHON):
        parts.append("a Python library")
    if not parts and report.has(Kind.NODE):
        parts.append("a Node library")
    if not parts:
        return "a repository I don't know how to use"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _license_phrase(spdx: str) -> str:
    if not spdx:
        return ", with no license"
    if spdx == "NOASSERTION":
        return ", with a custom license"
    return f", {spdx} licensed"


def _script_argv(rel: str, src: Path, py: Path, windows: bool) -> list[str] | None:
    path = src / rel
    suffix = PurePosixPath(rel).suffix.lower()
    if suffix == ".py":
        return [str(py), str(path)]
    if suffix == ".sh" and not windows:
        return ["bash", str(path)]
    if suffix == ".ps1" and windows:
        return [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(path),
        ]
    if suffix in {".bat", ".cmd"} and windows:
        return ["cmd", "/c", str(path)]
    return None


def build_plan(
    report: RepoReport,
    *,
    target_dir: Path,
    skills_root: Path,
    allow_scripts: bool = False,
    options: PlanOptions | None = None,
) -> InstallPlan:
    """Build the install plan. Nothing is executed here."""
    opts = options or PlanOptions()
    win = opts.windows
    src, venv = target_dir / "src", target_dir / "venv"
    vpy, vbin = venv_python(venv, win), venv_bin(venv, win)
    node = opts.node or shutil.which("node") or "node"
    plan = InstallPlan(
        name=report.name,
        source_url=report.url,
        commit=report.commit,
        target_dir=str(target_dir),
        allow_scripts=allow_scripts,
    )
    short = report.commit[:7]
    plan.steps.append(
        PlanStep(
            StepKind.COPY_SOURCE,
            f"Copy the code at commit {short} into Kairo's extensions folder.",
            data={"to": str(src), "subdir": report.subdir},
        )
    )
    py, nodeinfo = report.python, report.node
    needs_venv = False
    pip_target: list[str] = []
    if py and py.installable:
        if py.setup_py_logic and not allow_scripts:
            plan.warnings.append(
                "Skipped the Python package: its setup.py runs code while installing. "
                "Allow scripts to install it."
            )
        else:
            needs_venv, pip_target = True, [str(src)]
    elif py and py.requirements_file:
        needs_venv, pip_target = True, ["-r", str(src / py.requirements_file)]
    if not needs_venv and any(s.endswith(".py") for s in report.scripts):
        needs_venv = True
    if needs_venv:
        plan.steps.append(
            PlanStep(
                StepKind.CREATE_VENV,
                "Create a private Python environment for it.",
                argv=[
                    opts.uv,
                    "venv",
                    "--no-config",
                    "--quiet",
                    "--python",
                    _python_request(py.requires_python if py else "", opts),
                    str(venv),
                ],
                cwd=str(target_dir),
            )
        )
    if pip_target:
        plan.steps.append(
            PlanStep(
                StepKind.PIP_INSTALL,
                "Install the package and its dependencies into that environment.",
                argv=[
                    opts.uv,
                    "pip",
                    "install",
                    "--no-config",
                    "--no-sources",
                    "--python",
                    str(vpy),
                    *opts.pip_args,
                    *pip_target,
                ],
                cwd=str(target_dir),
            )
        )
    if nodeinfo and (nodeinfo.dependencies or nodeinfo.has_lockfile):
        verb = "ci" if nodeinfo.has_lockfile else "install"
        argv = [opts.npm, verb, "--no-audit", "--no-fund"]
        if not allow_scripts:
            argv += ["--ignore-scripts", "--omit=dev"]
        desc = "Install its Node packages" + (
            "." if allow_scripts else " without running any install scripts."
        )
        plan.steps.append(
            PlanStep(
                StepKind.NPM_INSTALL, desc, argv=[*argv, *opts.npm_args], cwd=str(src)
            )
        )
    elif nodeinfo and nodeinfo.lifecycle_scripts and allow_scripts:
        plan.warnings.append(
            "Its install scripts were allowed but there is nothing to install."
        )

    if report.skills:
        dest = skills_root / f"ext-{report.name}"
        plan.steps.append(
            PlanStep(
                StepKind.INSTALL_SKILLS,
                f"Add {len(report.skills)} skill(s) to Kairo's skills folder.",
                data={
                    "target_root": str(dest),
                    "skills": [{"name": s.name, "path": s.path} for s in report.skills],
                    "with_scripts": allow_scripts,
                },
            )
        )
        for s in report.skills:
            plan.registrations.append(
                Registration("skill", s.name, {"path": str(dest / slugify(s.name))})
            )

    mcp_launch: list[str] = []
    mcp = report.mcp
    subs = {
        "{venv_bin}": str(vbin),
        "{python}": str(vpy),
        "{node}": node,
        "{src}": str(src),
    }
    if mcp and mcp.launch and mcp.transport == "stdio":
        if mcp.runtime != "python" or needs_venv:
            mcp_launch = [_subst(tok, subs, win) for tok in mcp.launch]
    elif mcp and mcp.transport == "http":
        plan.warnings.append(
            "It's an HTTP MCP server; start it yourself and add its URL in settings."
        )
    elif mcp:
        plan.warnings.append("I couldn't work out how to start its MCP server.")

    commands: dict[str, list[str]] = {}
    launcher = PurePosixPath(mcp.launch[0]).name if mcp and mcp.launch else ""
    if py and pip_target and py.installable:
        for cmd in py.console_scripts:
            if cmd != launcher:
                exe = vbin / (f"{cmd}.exe" if win else cmd)
                commands[cmd] = [str(exe)]
    if nodeinfo:
        for cmd, rel in nodeinfo.bin.items():
            if not (mcp_launch and rel.lstrip("./") in " ".join(mcp_launch)):
                commands[cmd] = [node, str(src / rel.lstrip("./"))]
    for rel in report.scripts:
        argv = _script_argv(rel, src, vpy, win)
        if argv:
            commands[PurePosixPath(rel).stem] = argv
    if commands:
        tool = f"ext.{report.name}.run"
        plan.steps.append(
            PlanStep(
                StepKind.REGISTER_COMMANDS,
                f"Register the command{'s' if len(commands) > 1 else ''} "
                f"{', '.join(commands)} as the Kairo tool {tool}.",
                data={"tool": tool, "commands": commands},
            )
        )
        plan.registrations.append(Registration("command", tool, {"commands": commands}))
    if mcp_launch:
        server = {
            "name": f"ext-{report.name}",
            "command": mcp_launch[0],
            "args": mcp_launch[1:],
        }
        plan.steps.append(
            PlanStep(
                StepKind.REGISTER_MCP,
                "Register it as an MCP server so Kairo loads its tools.",
                data={"server": server},
            )
        )
        plan.steps.append(
            PlanStep(
                StepKind.VERIFY_MCP,
                "Start the server once and list its tools to check it works.",
                data={"timeout": opts.mcp_verify_timeout},
            )
        )
        plan.registrations.append(Registration("mcp_server", server["name"], server))
    plan.steps.append(
        PlanStep(
            StepKind.WRITE_MANIFEST, "Record what was installed so it can be removed."
        )
    )
    if not plan.registrations:
        plan.installable = False
        plan.blocked_reason = (
            "There's nothing in it I can use: no MCP server, skills or commands."
            if not plan.warnings
            else plan.warnings[0]
        )
    plan.explanation = _explain(report, plan, bool(pip_target or needs_venv))
    return plan


def _subst(token: str, subs: dict[str, str], windows: bool) -> str:
    for key, val in subs.items():
        if token.startswith(key):
            token = val + token[len(key) :]
            if key == "{venv_bin}" and windows:
                token = token.replace("/", "\\")  # one separator style on Windows
                if not token.endswith(".exe"):
                    token += ".exe"
    return token


def _explain(report: RepoReport, plan: InstallPlan, venv: bool) -> str:
    title = report.title if 0 < len(report.title) <= 40 else report.name
    first = f"{title} is {_kind_phrase(report)}{_license_phrase(report.license)}."
    if not plan.installable:
        return f"{first} {plan.blocked_reason}"
    how = "I'll install it in its own folder"
    if venv:
        how += " with a private Python environment"
    if any(s.kind == StepKind.NPM_INSTALL for s in plan.steps):
        how += ", and add its Node packages" + (
            "" if plan.allow_scripts else " without running their scripts"
        )
    gains = []
    for reg in plan.registrations:
        if reg.kind == "mcp_server":
            gains.append("its MCP tools")
    skills = [r.name for r in plan.registrations if r.kind == "skill"]
    if skills:
        gains.append(f"{len(skills)} skill{'s' if len(skills) != 1 else ''}")
    cmds = [r for r in plan.registrations if r.kind == "command"]
    if cmds:
        names = list(cmds[0].detail.get("commands", {}))
        gains.append("the command " + " and ".join(names[:2]))
    text = f"{first} {how}, then you'll get {', '.join(gains)}."
    worst = [f.message for f in report.flags if f.severity == Severity.HIGH][:2]
    if worst:
        text += " Heads up: " + " ".join(worst)
    elif report.flag("no_license"):
        text += " Heads up: it has no license."
    return text


__all__ = ["PlanOptions", "build_plan", "venv_bin", "venv_python"]

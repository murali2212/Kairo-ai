"""Data types for repository inspection, install plans and installed extensions.

All types serialise to plain JSON-compatible dicts (``to_dict``) so they can
travel in ``ActionResult.output``, be shown in the dashboard, and be written
to ``extension.json``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Kind(str, Enum):
    """What a repository contains. A repo can be several at once."""

    PYTHON = "python"
    NODE = "node"
    MCP_SERVER = "mcp_server"
    SKILLS = "skills"
    CLI = "cli"
    DOCKER = "docker"
    SCRIPTS = "scripts"
    BINARIES = "binaries"


class Severity(str, Enum):
    INFO = "info"
    WARN = "warn"
    HIGH = "high"


@dataclass(slots=True)
class RiskFlag:
    code: str  # stable identifier, e.g. "no_license", "install_scripts"
    severity: Severity
    message: str  # plain English, fit to be spoken
    evidence: list[str] = field(default_factory=list)  # file paths / snippets

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message": self.message,
            "evidence": list(self.evidence),
        }


@dataclass(slots=True)
class PythonInfo:
    name: str = ""
    version: str = ""
    description: str = ""
    requires_python: str = ""
    dependencies: list[str] = field(default_factory=list)
    console_scripts: dict[str, str] = field(default_factory=dict)  # name -> mod:fn
    modules: list[str] = field(default_factory=list)  # top-level import packages
    main_modules: list[str] = field(default_factory=list)  # packages with __main__
    has_pyproject: bool = False
    has_setup_py: bool = False
    setup_py_logic: list[str] = field(default_factory=list)  # suspicious constructs
    requirements_file: str = ""  # requirements.txt for script-only repos
    installable: bool = False  # pyproject/setup.cfg/setup.py present


@dataclass(slots=True)
class NodeInfo:
    name: str = ""
    version: str = ""
    description: str = ""
    bin: dict[str, str] = field(default_factory=dict)  # command -> relative js path
    main: str = ""
    scripts: dict[str, str] = field(default_factory=dict)
    lifecycle_scripts: dict[str, str] = field(default_factory=dict)
    dependencies: list[str] = field(default_factory=list)
    dev_dependencies: list[str] = field(default_factory=list)
    has_lockfile: bool = False
    license: str = ""


@dataclass(slots=True)
class McpServerInfo:
    runtime: str  # "python" | "node"
    transport: str = "stdio"  # "stdio" | "http"
    # Launch command relative to the install: tokens may use {venv_bin},
    # {python}, {node} and {src} placeholders, resolved by the planner.
    launch: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    env_hints: list[str] = field(default_factory=list)  # env vars it asks for


@dataclass(slots=True)
class SkillInfo:
    name: str
    description: str
    path: str  # relative to the repo root (directory of SKILL.md)


@dataclass(slots=True)
class RepoReport:
    """What ``extend.inspect_repo`` found. Nothing in it came from running code."""

    url: str
    host: str
    slug: str
    ref: str
    subdir: str
    commit: str
    name: str  # proposed extension name
    title: str
    summary: str
    kinds: list[Kind] = field(default_factory=list)
    license: str = ""  # SPDX id, "NOASSERTION" or "" (none)
    license_file: str = ""
    flags: list[RiskFlag] = field(default_factory=list)
    size_bytes: int = 0
    file_count: int = 0
    omitted_files: list[str] = field(default_factory=list)  # too large, not fetched
    last_commit_at: float = 0.0  # unix seconds, 0 if unknown
    archived: bool = False
    python: PythonInfo | None = None
    node: NodeInfo | None = None
    mcp: McpServerInfo | None = None
    skills: list[SkillInfo] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)  # CLI command names
    scripts: list[str] = field(default_factory=list)  # plain scripts (paths)
    binaries: list[str] = field(default_factory=list)
    docker_files: list[str] = field(default_factory=list)

    def has(self, kind: Kind) -> bool:
        return kind in self.kinds

    def flag(self, code: str) -> RiskFlag | None:
        return next((f for f in self.flags if f.code == code), None)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["kinds"] = [k.value for k in self.kinds]
        data["flags"] = [f.to_dict() for f in self.flags]
        return data


class StepKind(str, Enum):
    COPY_SOURCE = "copy_source"
    CREATE_VENV = "create_venv"
    PIP_INSTALL = "pip_install"
    NPM_INSTALL = "npm_install"
    INSTALL_SKILLS = "install_skills"
    REGISTER_COMMANDS = "register_commands"
    REGISTER_MCP = "register_mcp"
    VERIFY_MCP = "verify_mcp"
    WRITE_MANIFEST = "write_manifest"


@dataclass(slots=True)
class PlanStep:
    kind: StepKind
    description: str  # one plain-English sentence
    argv: list[str] = field(default_factory=list)  # exact command, if any
    cwd: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "description": self.description,
            "argv": list(self.argv),
            "cwd": self.cwd,
            "data": dict(self.data),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlanStep:
        return cls(
            kind=StepKind(data["kind"]),
            description=data.get("description", ""),
            argv=list(data.get("argv", [])),
            cwd=data.get("cwd", ""),
            data=dict(data.get("data", {})),
        )


@dataclass(slots=True)
class Registration:
    """Something the install makes visible to the rest of Kairo."""

    kind: str  # "mcp_server" | "skill" | "command"
    name: str
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "name": self.name, "detail": dict(self.detail)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Registration:
        return cls(data["kind"], data["name"], dict(data.get("detail", {})))


@dataclass(slots=True)
class InstallPlan:
    """Ordered, explicit steps. The installer executes exactly these."""

    name: str
    source_url: str
    commit: str
    target_dir: str
    steps: list[PlanStep] = field(default_factory=list)
    registrations: list[Registration] = field(default_factory=list)
    explanation: str = ""  # spoken
    warnings: list[str] = field(default_factory=list)
    allow_scripts: bool = False
    installable: bool = True
    blocked_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source_url": self.source_url,
            "commit": self.commit,
            "target_dir": self.target_dir,
            "steps": [s.to_dict() for s in self.steps],
            "registrations": [r.to_dict() for r in self.registrations],
            "explanation": self.explanation,
            "warnings": list(self.warnings),
            "allow_scripts": self.allow_scripts,
            "installable": self.installable,
            "blocked_reason": self.blocked_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InstallPlan:
        return cls(
            name=data["name"],
            source_url=data.get("source_url", ""),
            commit=data.get("commit", ""),
            target_dir=data.get("target_dir", ""),
            steps=[PlanStep.from_dict(s) for s in data.get("steps", [])],
            registrations=[
                Registration.from_dict(r) for r in data.get("registrations", [])
            ],
            explanation=data.get("explanation", ""),
            warnings=list(data.get("warnings", [])),
            allow_scripts=bool(data.get("allow_scripts", False)),
            installable=bool(data.get("installable", True)),
            blocked_reason=data.get("blocked_reason", ""),
        )


@dataclass(slots=True)
class McpToolInfo:
    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExtensionCapabilities:
    """What Kairo can do with one installed extension."""

    name: str
    mcp_server: str = ""  # registered MCP server name, if any
    mcp_tools: list[McpToolInfo] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)  # Kairo tool names (ext.*)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExtensionCapabilities:
        return cls(
            name=data["name"],
            mcp_server=data.get("mcp_server", ""),
            mcp_tools=[McpToolInfo(**t) for t in data.get("mcp_tools", [])],
            skills=list(data.get("skills", [])),
            commands=list(data.get("commands", [])),
            tools=list(data.get("tools", [])),
        )


__all__ = [
    "ExtensionCapabilities",
    "InstallPlan",
    "Kind",
    "McpServerInfo",
    "McpToolInfo",
    "NodeInfo",
    "PlanStep",
    "PythonInfo",
    "Registration",
    "RepoReport",
    "RiskFlag",
    "Severity",
    "SkillInfo",
    "StepKind",
]

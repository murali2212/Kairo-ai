"""Walk a fetched repository and work out what it is. Read-only, never executes.

Produces the facts that :mod:`kairo.extend.risk` and :mod:`kairo.extend.planner`
turn into risk flags and an install plan.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

from kairo.extend.detect_node import detect_node
from kairo.extend.detect_python import dep_name, detect_python
from kairo.extend.types import (
    Kind,
    McpServerInfo,
    NodeInfo,
    PythonInfo,
    SkillInfo,
)

SKIP_DIRS = frozenset(
    {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", "dist-info"}
)
BINARY_EXTS = frozenset(
    {
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".bin",
        ".msi",
        ".jar",
        ".node",
        ".pyd",
        ".appimage",
    }
)
SCRIPT_EXTS = frozenset({".sh", ".ps1", ".bat", ".cmd", ".py"})
_MAGIC = (
    b"\x7fELF",
    b"MZ",
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
)
PY_MCP_DEPS = frozenset({"mcp", "fastmcp"})
NODE_MCP_DEPS = frozenset({"@modelcontextprotocol/sdk", "fastmcp"})
_ENV_HINT = re.compile(
    r"\b[A-Z][A-Z0-9_]{1,40}_(?:API_KEY|TOKEN|SECRET|KEY|PASSWORD)\b"
)
_MAX_TEXT = 400_000


@dataclass(slots=True)
class RepoFacts:
    """Everything detected about a repository tree."""

    kinds: list[Kind] = field(default_factory=list)
    files: dict[str, int] = field(default_factory=dict)  # relpath -> size
    readme: str = ""
    readme_path: str = ""
    title: str = ""
    summary: str = ""
    texts: dict[str, str] = field(default_factory=dict)  # docs/scripts to scan
    python: PythonInfo | None = None
    node: NodeInfo | None = None
    mcp: McpServerInfo | None = None
    skills: list[SkillInfo] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    binaries: list[str] = field(default_factory=list)
    docker_files: list[str] = field(default_factory=list)
    minified: list[str] = field(default_factory=list)
    env_hints: list[str] = field(default_factory=list)

    @property
    def size_bytes(self) -> int:
        return sum(self.files.values())


def _read(path: Path, limit: int = _MAX_TEXT) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(limit)
    except OSError:
        return ""


def _is_binary(path: Path) -> bool:
    if path.suffix.lower() in BINARY_EXTS:
        return True
    try:
        with open(path, "rb") as fh:
            head = fh.read(4)
    except OSError:
        return False
    return any(head.startswith(m) for m in _MAGIC)


def _walk(root: Path) -> dict[str, int]:
    files: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            full = Path(dirpath, name)
            if full.is_symlink():
                continue
            rel = full.relative_to(root).as_posix()
            try:
                files[rel] = full.stat().st_size
            except OSError:
                continue
    return files


def summarise_readme(text: str) -> tuple[str, str]:
    """``(title, first-paragraph summary)`` from README markdown."""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    title = ""
    paragraphs: list[str] = []
    current: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            if not title:
                title = re.sub(r"<[^>]+>", "", line.lstrip("#")).strip()
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        if not line:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        current.append(line)
    if current:
        paragraphs.append(" ".join(current))
    for para in paragraphs:
        clean = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", para)  # images / badges
        clean = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", clean)  # links -> text
        clean = re.sub(r"<[^>]+>", "", clean)
        clean = re.sub(r"[*_`>|]", "", clean)
        clean = re.sub(r"\s+", " ", clean).strip(" -")
        if len(re.sub(r"[^A-Za-z]", "", clean)) >= 15:
            return title, clean[:300].rsplit(" ", 1)[0] if len(clean) > 300 else clean
    return title, ""


def _skills(root: Path, files: dict[str, int]) -> list[SkillInfo]:
    out: list[SkillInfo] = []
    for rel in files:
        if PurePosixPath(rel).name not in {"SKILL.md", "skill.md"}:
            continue
        text = _read(root / rel, 200_000)
        skill_dir = PurePosixPath(rel).parent.as_posix()
        name, desc = PurePosixPath(rel).parent.name or "skill", ""
        if text.startswith("---"):
            end = text.find("\n---", 3)
            try:
                meta = yaml.safe_load(text[3:end]) if end > 0 else None
            except yaml.YAMLError:
                meta = None
            if isinstance(meta, dict):
                name = str(meta.get("name") or name)
                desc = str(meta.get("description") or "")
        if any(s.path == skill_dir for s in out):
            continue
        out.append(SkillInfo(name=name, description=desc, path=skill_dir))
    return out


def _readme_mcp_config(text: str) -> dict[str, object] | None:
    """First ``"mcpServers"`` JSON snippet in the README, if any."""
    for block in re.findall(r"```[a-zA-Z]*\n(.*?)```", text, flags=re.S):
        if "mcpServers" not in block:
            continue
        try:
            data = json.loads(block)
        except ValueError:
            continue
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if isinstance(servers, dict) and servers:
            first = next(iter(servers.values()))
            if isinstance(first, dict):
                return first
    return None


def _mcp(root: Path, facts: RepoFacts) -> McpServerInfo | None:
    py, node = facts.python, facts.node
    py_deps = {dep_name(d) for d in (py.dependencies if py else [])}
    node_deps = set(node.dependencies) if node else set()
    readme = facts.readme
    snippet = _readme_mcp_config(readme)
    mentions = bool(re.search(r"\bMCP server\b|Model Context Protocol", readme, re.I))
    evidence: list[str] = []
    if py_deps & PY_MCP_DEPS:
        evidence.append(f"depends on {', '.join(sorted(py_deps & PY_MCP_DEPS))}")
    if node_deps & NODE_MCP_DEPS:
        evidence.append(f"depends on {', '.join(sorted(node_deps & NODE_MCP_DEPS))}")
    if snippet is not None:
        evidence.append("README shows an mcpServers config")
    elif mentions:
        evidence.append("README describes an MCP server")
    if not evidence:
        return None
    http = snippet is not None and "url" in snippet and "command" not in snippet
    code = " ".join(
        facts.texts.get(k, "") for k in facts.texts if k.endswith((".py", ".js", ".ts"))
    )
    if not http and "stdio" not in (readme + code).lower():
        http = bool(
            re.search(r"streamable-http|transport=['\"]sse['\"]", code + readme)
        )
    runtime, launch = "", []
    if py is not None and (py_deps & PY_MCP_DEPS or not (node_deps & NODE_MCP_DEPS)):
        runtime = "python"
        scripts = list(py.console_scripts)
        pick = next((s for s in scripts if "mcp" in s or "server" in s), None)
        pick = pick or (scripts[0] if scripts else None)
        if pick:
            launch = ["{venv_bin}/" + pick]
        elif py.main_modules:
            launch = ["{python}", "-m", py.main_modules[0]]
        else:
            for rel in ("server.py", "main.py", "src/server.py", "mcp_server.py"):
                if "mcp" in _read(root / rel, 100_000).lower():
                    launch = ["{python}", "{src}/" + rel]
                    break
    elif node is not None:
        runtime = "node"
        if node.bin:
            launch = ["{node}", "{src}/" + next(iter(node.bin.values())).lstrip("./")]
        elif node.main:
            launch = ["{node}", "{src}/" + node.main.lstrip("./")]
    env = snippet.get("env") if snippet else None
    hints = sorted(set(env) if isinstance(env, dict) else set()) or facts.env_hints
    return McpServerInfo(
        runtime=runtime,
        transport="http" if http else "stdio",
        launch=launch,
        evidence=evidence,
        env_hints=list(hints),
    )


def _is_script(root: Path, rel: str) -> bool:
    p = PurePosixPath(rel)
    if p.suffix.lower() not in SCRIPT_EXTS or len(p.parts) > 2:
        return False
    if len(p.parts) == 2 and p.parts[0] not in {"bin", "scripts"}:
        return False
    if p.name in {"setup.py", "conftest.py", "__init__.py"}:
        return False
    if p.suffix == ".py":
        head = _read(root / rel, 50_000)
        return head.startswith("#!") or "__main__" in head
    return True


def detect(root: Path) -> RepoFacts:
    """Detect everything about the tree at *root* (the repo or its subdir)."""
    facts = RepoFacts(files=_walk(root))
    for name in ("README.md", "README.rst", "README.txt", "README", "readme.md"):
        if name in facts.files:
            facts.readme, facts.readme_path = _read(root / name), name
            break
    facts.title, facts.summary = summarise_readme(facts.readme)
    for rel, size in facts.files.items():
        low = rel.lower()
        p = PurePosixPath(low)
        if size <= 300_000 and (
            p.suffix in {".md", ".sh", ".ps1", ".bat", ".txt", ".py", ".js", ".ts"}
            or p.name in {"dockerfile", ".env.example", "package.json"}
        ):
            if len(facts.texts) < 400:
                facts.texts[rel] = _read(root / rel, 300_000)
        if _is_binary(root / rel):
            facts.binaries.append(rel)
        if p.name in {
            "dockerfile",
            "docker-compose.yml",
            "docker-compose.yaml",
            "compose.yml",
            "compose.yaml",
        }:
            facts.docker_files.append(rel)
        if p.suffix == ".js" and (
            p.name.endswith(".min.js") or _long_lines(root / rel)
        ):
            facts.minified.append(rel)
    hint_text = facts.readme + facts.texts.get(".env.example", "")
    facts.env_hints = sorted(set(_ENV_HINT.findall(hint_text)))
    facts.python = detect_python(root)
    facts.node = detect_node(root)
    facts.skills = _skills(root, facts.files)
    facts.mcp = _mcp(root, facts)
    if facts.python and facts.python.installable:
        facts.commands += list(facts.python.console_scripts)
    if facts.node:
        facts.commands += [c for c in facts.node.bin if c not in facts.commands]
    if not ((facts.python and facts.python.installable) or facts.node):
        facts.scripts = [r for r in facts.files if _is_script(root, r)]
    _kinds(facts)
    return facts


def _long_lines(path: Path) -> bool:
    text = _read(path, 200_000)
    return any(len(line) > 3000 for line in text.splitlines())


def _kinds(facts: RepoFacts) -> None:
    pairs = [
        (Kind.PYTHON, facts.python is not None),
        (Kind.NODE, facts.node is not None),
        (Kind.MCP_SERVER, facts.mcp is not None),
        (Kind.SKILLS, bool(facts.skills)),
        (Kind.CLI, bool(facts.commands)),
        (Kind.DOCKER, bool(facts.docker_files)),
        (Kind.SCRIPTS, bool(facts.scripts)),
        (Kind.BINARIES, bool(facts.binaries)),
    ]
    facts.kinds = [k for k, present in pairs if present]


__all__ = ["RepoFacts", "detect", "summarise_readme"]

"""Static detection of Python packages (pyproject, setup.cfg, setup.py).

``setup.py`` is parsed with :mod:`ast`; it is never imported or executed.
"""

from __future__ import annotations

import ast
import configparser
import re
from pathlib import Path
from typing import Any

import tomllib

from kairo.extend.types import PythonInfo

# Constructs in setup.py that mean "runs more than a plain setup() call".
_RISKY_IMPORTS = frozenset(
    {"subprocess", "urllib", "requests", "httpx", "socket", "marshal", "ctypes"}
)
_RISKY_CALLS = frozenset({"exec", "eval", "compile", "__import__", "urlopen"})
_RISKY_ATTRS = frozenset(
    {"system", "popen", "urlopen", "urlretrieve", "rmtree", "b64decode", "spawn"}
)
_REQ_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def dep_name(requirement: str) -> str:
    """``"mcp[cli]>=1.2; python_version>'3.9'"`` -> ``"mcp"`` (normalised)."""
    match = _REQ_NAME.match(requirement or "")
    return re.sub(r"[-_.]+", "-", match.group(1)).lower() if match else ""


def _read(path: Path, limit: int = 2_000_000) -> str:
    if not path.is_file() or path.is_symlink():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _entry_points(text_or_list: Any) -> dict[str, str]:
    """Parse console_scripts given as INI text or a list of ``a = b:c``."""
    items = text_or_list.splitlines() if isinstance(text_or_list, str) else text_or_list
    out: dict[str, str] = {}
    for item in items or []:
        if isinstance(item, str) and "=" in item:
            name, _, target = item.partition("=")
            if name.strip() and target.strip():
                out[name.strip()] = target.strip()
    return out


def _from_pyproject(root: Path, info: PythonInfo) -> None:
    text = _read(root / "pyproject.toml")
    if not text:
        return
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return
    info.has_pyproject = True
    project = data.get("project") or {}
    poetry = (data.get("tool") or {}).get("poetry") or {}
    has_build = bool(data.get("build-system")) or bool(project) or bool(poetry)
    info.installable = info.installable or has_build
    info.name = str(project.get("name") or poetry.get("name") or info.name)
    info.version = str(project.get("version") or poetry.get("version") or info.version)
    info.description = str(
        project.get("description") or poetry.get("description") or info.description
    )
    info.requires_python = str(project.get("requires-python") or info.requires_python)
    for dep in project.get("dependencies") or []:
        if isinstance(dep, str):
            info.dependencies.append(dep)
    for name in (poetry.get("dependencies") or {}).keys():
        if name.lower() != "python":
            info.dependencies.append(str(name))
    scripts = dict(project.get("scripts") or {})
    scripts.update(poetry.get("scripts") or {})
    eps = (project.get("entry-points") or {}).get("console_scripts") or {}
    scripts.update(eps)
    for name, target in scripts.items():
        if isinstance(target, str):
            info.console_scripts[str(name)] = target


def _from_setup_cfg(root: Path, info: PythonInfo) -> None:
    text = _read(root / "setup.cfg")
    if not text:
        return
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read_string(text)
    except configparser.Error:
        return
    if cfg.has_section("metadata"):
        info.installable = True
        info.name = info.name or cfg.get("metadata", "name", fallback="")
        info.version = info.version or cfg.get("metadata", "version", fallback="")
    reqs = cfg.get("options", "install_requires", fallback="")
    info.dependencies += [r.strip() for r in reqs.splitlines() if r.strip()]
    eps = cfg.get("options.entry_points", "console_scripts", fallback="")
    for k, v in _entry_points(eps).items():
        info.console_scripts.setdefault(k, v)


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def analyse_setup_py(source: str) -> tuple[dict[str, Any], list[str]]:
    """Return ``(literal setup() kwargs, risky constructs found)``."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return {}, ["setup.py could not be parsed"]
    kwargs: dict[str, Any] = {}
    risky: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            fname = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
            if fname == "setup":
                for kw in node.keywords:
                    if kw.arg:
                        kwargs[kw.arg] = _literal(kw.value)
                        if kw.arg == "cmdclass":
                            risky.append("custom install commands (cmdclass)")
        label = ""
        if isinstance(node, ast.Name) and node.id in _RISKY_CALLS:
            label = f"uses {node.id}"
        elif isinstance(node, ast.Attribute) and node.attr in _RISKY_ATTRS:
            label = f"uses {node.attr}"
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names]
            if isinstance(node, ast.ImportFrom) and node.module:
                mods.append(node.module)
            heads = {m.split(".")[0] for m in mods} & _RISKY_IMPORTS
            label = f"imports {sorted(heads)[0]}" if heads else ""
        if label and label not in risky:
            risky.append(label)
    return kwargs, risky


def _from_setup_py(root: Path, info: PythonInfo) -> None:
    text = _read(root / "setup.py")
    if not text:
        return
    info.has_setup_py = True
    info.installable = True
    kwargs, risky = analyse_setup_py(text)
    info.setup_py_logic = risky
    if isinstance(kwargs.get("name"), str):
        info.name = info.name or kwargs["name"]
    if isinstance(kwargs.get("version"), str):
        info.version = info.version or kwargs["version"]
    for req in kwargs.get("install_requires") or []:
        if isinstance(req, str):
            info.dependencies.append(req)
    eps = kwargs.get("entry_points") or {}
    if isinstance(eps, dict):
        for k, v in _entry_points(eps.get("console_scripts")).items():
            info.console_scripts.setdefault(k, v)


def _modules(root: Path, info: PythonInfo) -> None:
    for base in (root, root / "src"):
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if child.is_dir() and (child / "__init__.py").is_file():
                info.modules.append(child.name)
                if (child / "__main__.py").is_file():
                    info.main_modules.append(child.name)


def detect_python(root: Path) -> PythonInfo | None:
    """Python package info for *root*, or None if it is not a Python project."""
    info = PythonInfo()
    _from_pyproject(root, info)
    _from_setup_cfg(root, info)
    _from_setup_py(root, info)
    req = root / "requirements.txt"
    if req.is_file() and not req.is_symlink():
        info.requirements_file = "requirements.txt"
        if not info.installable:
            for line in _read(req).splitlines():
                line = line.strip()
                if line and not line.startswith(("#", "-")):
                    info.dependencies.append(line)
    _modules(root, info)
    if not (info.installable or info.requirements_file):
        return None
    info.dependencies = list(dict.fromkeys(info.dependencies))
    return info


__all__ = ["analyse_setup_py", "dep_name", "detect_python"]

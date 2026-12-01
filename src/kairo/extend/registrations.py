"""Make an installed extension visible to the platform: MCP config and skills.

MCP servers go into the platform's ``[tools.mcp] servers`` setting in
``config.toml`` (read by ``kairo.mcp.loader.load_mcp_tools_from_config`` and
``SystemBuilder``). That setting is inline JSON or a path to a JSON file:

* empty: Kairo points it at ``extensions/mcp_servers.json`` and owns that file;
* a file path: the entry is appended to that file;
* inline JSON: the inline list is rewritten with the entry appended.

Every entry Kairo adds carries ``"kairo_extension": <name>`` so removal
deletes exactly what was added (the platform loader ignores unknown keys).

Skills are imported with the platform ``SkillImporter`` into
``<skills_dir>/ext-<name>/<skill>/``, the "sourced" layout that
``kairo.skills.loader.discover_skills`` already scans.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import tomlkit

from kairo.extend.store import ExtendPaths, write_json_atomic
from kairo.extend.urls import slugify

MARKER = "kairo_extension"
POINTER = "extensions/mcp_servers.json"


class RegistrationError(RuntimeError):
    pass


def _load_doc(paths: ExtendPaths) -> tomlkit.TOMLDocument:
    try:
        return tomlkit.parse(paths.config_toml.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return tomlkit.document()
    except Exception as exc:  # noqa: BLE001 - tomlkit raises many types
        raise RegistrationError(f"config.toml could not be read: {exc}") from exc


def _mcp_table(doc: tomlkit.TOMLDocument) -> Any:
    tools = doc.get("tools")
    if tools is None:
        tools = tomlkit.table(is_super_table=True)
        doc["tools"] = tools
    mcp = tools.get("mcp")
    if mcp is None:
        mcp = tomlkit.table()
        tools["mcp"] = mcp
    return mcp


def _save_doc(paths: ExtendPaths, doc: tomlkit.TOMLDocument) -> None:
    paths.config_toml.parent.mkdir(parents=True, exist_ok=True)
    tmp = paths.config_toml.with_suffix(".toml.kairo-tmp")
    tmp.write_text(tomlkit.dumps(doc), encoding="utf-8")
    tmp.replace(paths.config_toml)


def _resolve_file(paths: ExtendPaths, raw: str) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else paths.root / path


def _read_list(path: Path) -> list[Any]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8") or "[]")
    return [data] if isinstance(data, dict) else list(data)


def _without(entries: list[Any], ext: str, name: str = "") -> list[Any]:
    def keep(e: Any) -> bool:
        if not isinstance(e, dict):
            return True
        return e.get(MARKER) != ext and not (name and e.get("name") == name)

    return [e for e in entries if keep(e)]


def mcp_enabled(paths: ExtendPaths) -> bool:
    mcp = (_load_doc(paths).get("tools") or {}).get("mcp") or {}
    return bool(mcp.get("enabled", True))


def register_mcp(
    paths: ExtendPaths, ext: str, server: dict[str, Any]
) -> dict[str, Any]:
    """Add *server* to the platform MCP config. Returns undo detail."""
    entry = {**server, MARKER: ext}
    doc = _load_doc(paths)
    mcp = _mcp_table(doc)
    raw = str(mcp.get("servers", "") or "").strip()
    try:
        if not raw:
            write_json_atomic(paths.mcp_file, [entry])
            mcp["servers"] = POINTER
            _save_doc(paths, doc)
            return {"mode": "pointer_added", "file": str(paths.mcp_file)}
        if raw.startswith(("[", "{")):
            entries = json.loads(raw)
            entries = [entries] if isinstance(entries, dict) else list(entries)
            mcp["servers"] = json.dumps([*_without(entries, ext, entry["name"]), entry])
            _save_doc(paths, doc)
            return {"mode": "inline"}
        path = _resolve_file(paths, raw)
        entries = _without(_read_list(path), ext, entry["name"])
        write_json_atomic(path, [*entries, entry])
        return {"mode": "file", "file": str(path)}
    except (ValueError, TypeError, OSError) as exc:
        raise RegistrationError(f"Could not update the MCP server list: {exc}") from exc


def unregister_mcp(paths: ExtendPaths, ext: str) -> bool:
    """Remove every MCP entry added for *ext*. True if anything was removed."""
    doc = _load_doc(paths)
    mcp = (doc.get("tools") or {}).get("mcp")
    if mcp is None:
        return False
    raw = str(mcp.get("servers", "") or "").strip()
    if not raw:
        return False
    if raw.startswith(("[", "{")):
        entries = json.loads(raw)
        entries = [entries] if isinstance(entries, dict) else list(entries)
        kept = _without(entries, ext)
        if len(kept) == len(entries):
            return False
        mcp["servers"] = json.dumps(kept) if kept else ""
        _save_doc(paths, doc)
        return True
    path = _resolve_file(paths, raw)
    entries = _read_list(path)
    kept = _without(entries, ext)
    if len(kept) == len(entries):
        return False
    if not kept and path.resolve() == paths.mcp_file.resolve():
        path.unlink(missing_ok=True)
        del mcp["servers"]
        _save_doc(paths, doc)
    else:
        write_json_atomic(path, kept)
    return True


def registered_servers(paths: ExtendPaths) -> list[dict[str, Any]]:
    """MCP entries as the platform would resolve them (for checks and tests)."""
    from kairo.core.config import resolve_mcp_servers

    mcp = (_load_doc(paths).get("tools") or {}).get("mcp") or {}
    raw = str(mcp.get("servers", "") or "")
    return resolve_mcp_servers(raw, paths.root) if raw.strip() else []


def skill_dir_name(name: str) -> str:
    return slugify(name)


def install_skills(
    tree: Path,
    skills: list[dict[str, str]],
    target_root: Path,
    *,
    with_scripts: bool,
) -> tuple[list[str], list[str]]:
    """Import skills with the platform importer. Returns ``(installed, warnings)``."""
    from kairo.skills.importer import SkillImporter
    from kairo.skills.parser import SkillParser
    from kairo.skills.sources.base import ResolvedSkill
    from kairo.skills.tool_translator import ToolTranslator

    importer = SkillImporter(
        SkillParser(), ToolTranslator(), target_root=target_root.parent
    )
    installed: list[str] = []
    warnings: list[str] = []
    for skill in skills:
        src = (tree / skill["path"]).resolve()
        if not src.is_relative_to(tree.resolve()):
            warnings.append(f"Skipped skill {skill['name']}: path escapes the repo")
            continue
        resolved = ResolvedSkill(
            name=skill_dir_name(skill["name"]),
            source=target_root.name,
            path=src,
            category="extension",
            description="",
            commit="",
        )
        result = importer.import_skill(
            resolved,
            with_scripts=with_scripts,
            force=True,
            confirm_dangerous=with_scripts,
        )
        if result.success and not result.skipped:
            installed.append(skill["name"])
        else:
            warnings.append(
                f"Skipped skill {skill['name']}: " + "; ".join(result.warnings)
            )
    return installed, warnings


__all__ = [
    "MARKER",
    "POINTER",
    "RegistrationError",
    "install_skills",
    "mcp_enabled",
    "register_mcp",
    "registered_servers",
    "skill_dir_name",
    "unregister_mcp",
]

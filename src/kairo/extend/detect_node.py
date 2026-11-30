"""Static detection of Node packages from ``package.json`` (never runs npm)."""

from __future__ import annotations

import json
from pathlib import Path

from kairo.extend.types import NodeInfo

# npm runs these automatically on install unless --ignore-scripts is given.
LIFECYCLE_SCRIPTS = (
    "preinstall",
    "install",
    "postinstall",
    "preprepare",
    "prepare",
    "postprepare",
)


def detect_node(root: Path) -> NodeInfo | None:
    """Node package info for *root*, or None without a valid package.json."""
    pkg = root / "package.json"
    if not pkg.is_file() or pkg.is_symlink():
        return None
    try:
        data = json.loads(pkg.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    info = NodeInfo(
        name=str(data.get("name") or ""),
        version=str(data.get("version") or ""),
        description=str(data.get("description") or ""),
        main=str(data.get("main") or ""),
    )
    lic = data.get("license")
    info.license = lic if isinstance(lic, str) else str((lic or {}).get("type", ""))
    bin_field = data.get("bin")
    if isinstance(bin_field, str) and bin_field:
        info.bin[info.name.split("/")[-1] or "main"] = bin_field
    elif isinstance(bin_field, dict):
        info.bin = {str(k): str(v) for k, v in bin_field.items() if isinstance(v, str)}
    scripts = data.get("scripts")
    if isinstance(scripts, dict):
        info.scripts = {str(k): str(v) for k, v in scripts.items()}
        info.lifecycle_scripts = {
            k: v for k, v in info.scripts.items() if k in LIFECYCLE_SCRIPTS
        }
    for key, target in (
        ("dependencies", info.dependencies),
        ("devDependencies", info.dev_dependencies),
    ):
        deps = data.get(key)
        if isinstance(deps, dict):
            target.extend(str(k) for k in deps)
    info.has_lockfile = any(
        (root / name).is_file() for name in ("package-lock.json", "npm-shrinkwrap.json")
    )
    return info


__all__ = ["LIFECYCLE_SCRIPTS", "detect_node"]

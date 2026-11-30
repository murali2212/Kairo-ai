"""The ``[models]`` section of ``kairo.toml`` (keys are never stored here).

```toml
[models.roles]          # role -> ordered fallback chain of "provider:model"
fast = ["groq:llama-3.3-70b-versatile", "ollama:qwen3:8b"]
[models.cloud_roles]    # last cloud chains, restored by "go back to cloud"
[models.ttft_budget_ms] # per-role time-to-first-token budget
fast = 1500
[models.providers.custom]
base_url = "http://192.168.1.20:8000/v1"
```

Saving rewrites only the ``[models]`` table and keeps every other section and
its comments (``tomlkit``).
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomllib

from kairo.models.catalog import DEFAULT_ROLES, DEFAULT_TTFT_BUDGET_MS


def default_config_path() -> Path:
    """``$KAIRO_HOME/kairo.toml``, else ``%APPDATA%\\Kairo\\kairo.toml`` on
    Windows, else the platform config dir."""
    home = os.environ.get("KAIRO_HOME")
    if home:
        return Path(home).expanduser() / "kairo.toml"
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "Kairo" / "kairo.toml"
    from kairo.core.paths import get_config_dir

    return get_config_dir() / "kairo.toml"


def _chains(raw: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if isinstance(raw, dict):
        for role, chain in raw.items():
            if isinstance(chain, str):
                chain = [chain]
            if isinstance(chain, list):
                out[str(role)] = [str(c) for c in chain if str(c).strip()]
    return out


@dataclass(slots=True)
class ModelConfig:
    roles: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_ROLES.items()}
    )
    cloud_roles: dict[str, list[str]] = field(default_factory=dict)
    ttft_budget_ms: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_TTFT_BUDGET_MS)
    )
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    path: Path | None = None

    @classmethod
    def load(cls, path: Path | str | None) -> "ModelConfig":
        """Read ``[models]`` from *path*; missing file or section -> defaults."""
        cfg = cls(path=Path(path) if path else None)
        if cfg.path is None or not cfg.path.exists():
            return cfg
        with cfg.path.open("rb") as fh:
            data = tomllib.load(fh)
        models = data.get("models", {}) if isinstance(data, dict) else {}
        roles = _chains(models.get("roles"))
        if roles:
            merged = {k: list(v) for k, v in DEFAULT_ROLES.items()}
            merged.update(roles)
            cfg.roles = merged
        cfg.cloud_roles = _chains(models.get("cloud_roles"))
        budgets = models.get("ttft_budget_ms")
        if isinstance(budgets, dict):
            for role, ms in budgets.items():
                if isinstance(ms, (int, float)) and ms > 0:
                    cfg.ttft_budget_ms[str(role)] = float(ms)
        provs = models.get("providers")
        if isinstance(provs, dict):
            cfg.providers = {
                str(k): dict(v) for k, v in provs.items() if isinstance(v, dict)
            }
        return cfg

    def save(self) -> None:
        """Write the ``[models]`` table back, preserving the rest of the file."""
        if self.path is None:
            return
        import tomlkit

        self.path.parent.mkdir(parents=True, exist_ok=True)
        doc = (
            tomlkit.parse(self.path.read_text(encoding="utf-8"))
            if self.path.exists()
            else tomlkit.document()
        )
        models = doc.get("models")
        if models is None:
            models = tomlkit.table()
            doc["models"] = models
        models["roles"] = _table(self.roles)
        if self.cloud_roles:
            models["cloud_roles"] = _table(self.cloud_roles)
        elif "cloud_roles" in models:
            del models["cloud_roles"]
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(tomlkit.dumps(doc), encoding="utf-8")
        tmp.replace(self.path)


def _table(chains: dict[str, list[str]]) -> Any:
    import tomlkit

    table = tomlkit.table()
    for role, chain in chains.items():
        table[role] = list(chain)
    return table


__all__ = ["ModelConfig", "default_config_path"]

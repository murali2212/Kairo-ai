"""Risk flags for an inspected repository (plain-English, fit to be spoken)."""

from __future__ import annotations

import re
import time

from kairo.extend.detect import RepoFacts
from kairo.extend.fetch import FetchedSource
from kairo.extend.types import RiskFlag, Severity

LARGE_REPO_BYTES = 100 * 1024 * 1024
LARGE_REPO_FILES = 10_000
STALE_SECONDS = 2 * 365 * 24 * 3600

_PIPE_SHELL = re.compile(
    r"(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b"
    r"|(?:iwr|irm|invoke-webrequest|invoke-restmethod)\b[^\n|]*\|\s*iex\b",
    re.I,
)
_NETWORK = re.compile(
    r"\b(?:curl|wget|https?://|node-gyp|prebuild-install|download)", re.I
)
_OBFUSCATED = re.compile(
    r"exec\s*\(\s*(?:base64|zlib|marshal|codecs)|eval\s*\(\s*(?:atob|Buffer\.from)"
    r"|[A-Za-z0-9+/]{2000,}={0,2}"
)


def _flag(
    code: str, sev: Severity, msg: str, evidence: list[str] | None = None
) -> RiskFlag:
    return RiskFlag(code, sev, msg, list(evidence or [])[:10])


def assess(
    facts: RepoFacts,
    source: FetchedSource,
    license_spdx: str,
    *,
    now: float | None = None,
) -> list[RiskFlag]:
    """Every risk flag that applies, most severe first."""
    flags: list[RiskFlag] = []
    now = time.time() if now is None else now
    if not license_spdx:
        flags.append(
            _flag(
                "no_license",
                Severity.WARN,
                "It has no license, so reuse rights are unclear.",
            )
        )
    py, node = facts.python, facts.node
    if py and py.setup_py_logic:
        flags.append(
            _flag(
                "install_time_code",
                Severity.HIGH,
                "Its setup.py runs its own code while installing.",
                py.setup_py_logic,
            )
        )
    if node and node.lifecycle_scripts:
        scripts = [f"{k}: {v}" for k, v in node.lifecycle_scripts.items()]
        flags.append(
            _flag(
                "install_scripts",
                Severity.HIGH,
                "It has npm install scripts; I won't run them unless you allow it.",
                scripts,
            )
        )
        if any(_NETWORK.search(v) for v in node.lifecycle_scripts.values()):
            flags.append(
                _flag(
                    "network_postinstall",
                    Severity.HIGH,
                    "Its install scripts download things from the internet.",
                    scripts,
                )
            )
    pipe = [rel for rel, text in facts.texts.items() if _PIPE_SHELL.search(text)]
    if pipe:
        flags.append(
            _flag(
                "pipe_to_shell",
                Severity.HIGH,
                "Its instructions pipe a downloaded script straight into a shell.",
                pipe,
            )
        )
    if facts.binaries:
        flags.append(
            _flag(
                "prebuilt_binaries",
                Severity.WARN,
                "It ships prebuilt programs I can't review.",
                facts.binaries,
            )
        )
    obf = [
        rel
        for rel, text in facts.texts.items()
        if rel.endswith((".py", ".js", ".ts", ".sh")) and _OBFUSCATED.search(text)
    ]
    if obf or facts.minified:
        flags.append(
            _flag(
                "obfuscated_code",
                Severity.WARN,
                "Some of its code is minified or obfuscated.",
                obf + facts.minified,
            )
        )
    count = len(facts.files)
    if (
        facts.size_bytes > LARGE_REPO_BYTES
        or count > LARGE_REPO_FILES
        or source.omitted
    ):
        flags.append(
            _flag(
                "large_repo",
                Severity.WARN,
                f"It's large ({facts.size_bytes // (1024 * 1024)} MB, {count} files)"
                + (
                    f"; {len(source.omitted)} big files were not downloaded."
                    if source.omitted
                    else "."
                ),
                source.omitted,
            )
        )
    if facts.env_hints:
        flags.append(
            _flag(
                "needs_credentials",
                Severity.WARN,
                "It asks for API keys or tokens: "
                + ", ".join(facts.env_hints[:5])
                + ".",
                facts.env_hints,
            )
        )
    if source.archived:
        flags.append(
            _flag(
                "archived",
                Severity.WARN,
                "The repository is archived and no longer maintained.",
            )
        )
    if source.last_commit_at and now - source.last_commit_at > STALE_SECONDS:
        years = int((now - source.last_commit_at) // (365 * 24 * 3600))
        flags.append(
            _flag(
                "stale",
                Severity.INFO,
                f"It hasn't been updated in about {years} years.",
            )
        )
    if source.symlinks or source.submodules:
        flags.append(
            _flag(
                "links_skipped",
                Severity.INFO,
                "Its symlinks and submodules were not downloaded.",
                source.symlinks + source.submodules,
            )
        )
    if facts.docker_files and not (py or node or facts.skills):
        flags.append(
            _flag(
                "docker_only",
                Severity.INFO,
                "It runs in Docker, which I don't set up automatically.",
                facts.docker_files,
            )
        )
    order = {Severity.HIGH: 0, Severity.WARN: 1, Severity.INFO: 2}
    flags.sort(key=lambda f: order[f.severity])
    return flags


__all__ = ["assess"]

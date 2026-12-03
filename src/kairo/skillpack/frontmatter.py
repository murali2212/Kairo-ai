"""Read SKILL.md files the same way the platform loader does.

The platform loader (:func:`kairo.skills.loader.load_skill_markdown`) silently
falls back to a lenient manifest when the frontmatter is broken. The skill pack
needs to *see* those problems (to validate bundled skills and to read fields
the platform manifest drops, such as ``allowed-tools``), so this module exposes
the raw frontmatter with explicit errors.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SKILL_FILE = "SKILL.md"
TRIGGERS_KEY = "kairo-triggers"
"""``metadata`` key holding ``;``-separated trigger phrases for the ranker."""
SUMMARY_KEY = "kairo-summary"
"""``metadata`` key holding the short instructions injected into the prompt."""


class FrontmatterError(ValueError):
    """Raised when a SKILL.md has no parseable YAML frontmatter."""


@dataclass(frozen=True, slots=True)
class SkillDocument:
    """A parsed SKILL.md: raw frontmatter mapping plus markdown body."""

    frontmatter: dict[str, Any]
    body: str


def split_frontmatter(raw: str) -> SkillDocument:
    """Split ``raw`` SKILL.md text into frontmatter and body.

    Uses the same delimiter rules as the platform loader: the file must start
    with ``---`` and the block ends at the next line that starts with ``---``.

    Raises:
        FrontmatterError: no frontmatter block, an unterminated block, invalid
            YAML, or YAML that is not a mapping.
    """
    if not raw.startswith("---"):
        raise FrontmatterError("SKILL.md must start with a '---' frontmatter block")
    rest = raw[3:]
    if rest.startswith("\r\n"):
        rest = rest[2:]
    elif rest.startswith("\n"):
        rest = rest[1:]
    if rest.startswith("---"):  # empty block: "---\n---"
        block, after = "", rest[3:]
    else:
        end = rest.find("\n---")
        if end == -1:
            raise FrontmatterError(
                "Unterminated frontmatter block (missing closing '---')"
            )
        block, after = rest[:end], rest[end + 4 :]
    try:
        data = yaml.safe_load(block)
    except yaml.YAMLError as exc:
        raise FrontmatterError(f"Invalid YAML frontmatter: {exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise FrontmatterError("Frontmatter must be a YAML mapping")
    # Drop the remainder of the closing delimiter line, then blank lines before
    # the first heading, so the body starts at its first real line.
    newline = after.find("\n")
    body = after[newline + 1 :] if newline != -1 else ""
    body = body.lstrip("\r\n")
    return SkillDocument(frontmatter=data, body=body)


def read_skill_document(skill_dir: str | Path) -> SkillDocument:
    """Read and split ``<skill_dir>/SKILL.md``."""
    path = Path(skill_dir) / SKILL_FILE
    return split_frontmatter(path.read_text(encoding="utf-8"))


def parse_allowed_tools(value: Any) -> list[str]:
    """Normalise an ``allowed-tools`` value to a list of tool names.

    The agentskills.io spec defines it as a space-separated string; some
    vendors use a YAML list or commas. All three forms are accepted.
    """
    if value is None:
        return []
    if isinstance(value, str):
        parts = value.replace(",", " ").split()
    elif isinstance(value, (list, tuple)):
        parts = [str(v).strip() for v in value]
    else:
        raise TypeError("allowed-tools must be a string or a list of strings")
    return [p for p in parts if p]


def parse_summary(metadata: Any) -> str:
    """Return ``metadata.kairo-summary`` (one short paragraph) or ''."""
    if not isinstance(metadata, dict):
        return ""
    value = metadata.get(SUMMARY_KEY)
    return " ".join(str(value).split()) if value else ""


def parse_triggers(metadata: Any) -> list[str]:
    """Return the trigger phrases stored under ``metadata.kairo-triggers``."""
    if not isinstance(metadata, dict):
        return []
    raw = metadata.get(TRIGGERS_KEY)
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = [str(v) for v in raw]
    else:
        items = str(raw).split(";")
    return [t.strip() for t in items if t.strip()]


__all__ = [
    "FrontmatterError",
    "SKILL_FILE",
    "SUMMARY_KEY",
    "SkillDocument",
    "TRIGGERS_KEY",
    "parse_allowed_tools",
    "parse_summary",
    "parse_triggers",
    "read_skill_document",
    "split_frontmatter",
]

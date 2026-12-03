"""Validate a skill directory against the agentskills.io spec and Kairo rules.

Checks, in order:

* ``SKILL.md`` exists, has YAML frontmatter, and passes the platform
  :class:`~kairo.skills.parser.SkillParser` strict pass.
* ``name`` matches the directory name (spec rule).
* ``description`` is long enough to be useful for routing.
* Top-level fields are spec fields; fields the platform maps (``version``,
  ``author``...) are warnings, anything else is an error.
* ``allowed-tools`` only names canonical tools from ``TOOL_CATALOG``.
* Every relative file the body links to (``[x](references/a.md)`` or a
  backticked ``scripts/foo.py``) exists inside the skill directory.
* No symlinks anywhere in the skill (the platform importer refuses them too).
* Python helper scripts compile.
* A vendored skill (one with a ``.source`` sidecar) ships a license file.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

from kairo.skillpack.frontmatter import (
    SKILL_FILE,
    FrontmatterError,
    parse_allowed_tools,
    read_skill_document,
)

MIN_DESCRIPTION_CHARS = 20
MAX_BODY_LINES = 500  # agentskills.io recommendation for SKILL.md
RESOURCE_DIRS = ("scripts", "references", "assets", "templates")
LICENSE_NAMES = ("LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING")

_LINK_RE = re.compile(r"\]\(([A-Za-z0-9_.:/%~-]+)(?:#[^)]*)?\)")
_CODE_PATH_RE = re.compile(
    r"`((?:scripts|references|assets|templates)/[A-Za-z0-9_./-]+?)`"
)


@dataclass(slots=True)
class SkillValidation:
    """Outcome of :func:`validate_skill_dir`."""

    path: Path
    name: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    referenced_files: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _catalog_names() -> Collection[str]:
    from kairo.assistant.contracts import TOOL_CATALOG

    return TOOL_CATALOG.keys()


def referenced_paths(body: str) -> list[str]:
    """Relative file paths a SKILL.md body points at, in first-seen order."""
    seen: dict[str, None] = {}
    for match in _LINK_RE.finditer(body):
        target = match.group(1)
        if "://" in target or target.startswith(("mailto:", "/", "\\")):
            continue
        if target.startswith("./"):
            target = target[2:]
        seen.setdefault(target, None)
    for match in _CODE_PATH_RE.finditer(body):
        target = match.group(1).rstrip(".")
        if any(ch in target for ch in "*<>{}"):
            continue  # a pattern or placeholder, not a concrete file
        seen.setdefault(target, None)
    return list(seen)


def _check_python(path: Path, rel: str, result: SkillValidation) -> None:
    try:
        source = path.read_text(encoding="utf-8")
        compile(source, str(path), "exec")
    except (SyntaxError, UnicodeDecodeError) as exc:
        result.errors.append(f"{rel} does not compile: {exc}")


def validate_skill_dir(
    path: str | Path,
    *,
    tool_names: Collection[str] | None = None,
    min_description_chars: int = MIN_DESCRIPTION_CHARS,
) -> SkillValidation:
    """Validate one skill directory and return every problem found.

    Args:
        path: The skill directory (the folder that holds ``SKILL.md``).
        tool_names: Canonical tool names ``allowed-tools`` may use. Defaults to
            the keys of :data:`kairo.assistant.contracts.TOOL_CATALOG`.
        min_description_chars: Shortest acceptable ``description``.
    """
    from kairo.skills.parser import (
        FIELD_MAPPING,
        SPEC_FIELDS,
        SkillParseError,
        SkillParser,
    )

    skill_dir = Path(path)
    result = SkillValidation(path=skill_dir)
    if not skill_dir.is_dir():
        result.errors.append(f"Not a directory: {skill_dir}")
        return result
    if not (skill_dir / SKILL_FILE).is_file():
        result.errors.append(f"Missing {SKILL_FILE}")
        return result

    try:
        doc = read_skill_document(skill_dir)
    except (FrontmatterError, UnicodeDecodeError) as exc:
        result.errors.append(str(exc))
        return result
    fm = doc.frontmatter

    try:
        manifest = SkillParser().parse_frontmatter(fm, markdown_content=doc.body)
        result.name = manifest.name
    except SkillParseError as exc:
        result.errors.append(f"Platform parser rejected frontmatter: {exc}")
        result.name = str(fm.get("name", ""))

    if result.name and result.name != skill_dir.name:
        result.errors.append(
            f"name '{result.name}' must match the directory name '{skill_dir.name}'"
        )

    description = fm.get("description")
    if isinstance(description, str) and len(description.strip()) < (
        min_description_chars
    ):
        result.errors.append(
            f"description is {len(description.strip())} chars; "
            f"at least {min_description_chars} needed to route requests"
        )

    for key in fm:
        if key in SPEC_FIELDS:
            continue
        if key in FIELD_MAPPING:
            result.warnings.append(
                f"non-spec field '{key}' (mapped by the platform parser)"
            )
        else:
            result.errors.append(f"unknown frontmatter field '{key}'")

    metadata = fm.get("metadata")
    if metadata is not None and not isinstance(metadata, dict):
        result.errors.append("metadata must be a mapping")

    try:
        result.allowed_tools = parse_allowed_tools(fm.get("allowed-tools"))
    except TypeError as exc:
        result.errors.append(str(exc))
    known = _catalog_names() if tool_names is None else tool_names
    for tool in result.allowed_tools:
        if tool not in known:
            result.errors.append(f"allowed-tools names unknown tool '{tool}'")

    root = skill_dir.resolve()
    for rel in referenced_paths(doc.body):
        result.referenced_files.append(rel)
        target = (skill_dir / rel).resolve()
        if not target.is_relative_to(root):
            result.errors.append(f"reference escapes the skill directory: {rel}")
        elif not target.exists():
            result.errors.append(f"referenced file does not exist: {rel}")

    body_lines = doc.body.count("\n") + 1
    if body_lines > MAX_BODY_LINES:
        result.warnings.append(
            f"SKILL.md body has {body_lines} lines (> {MAX_BODY_LINES} recommended)"
        )

    for item in sorted(skill_dir.rglob("*")):
        rel = item.relative_to(skill_dir).as_posix()
        if item.is_symlink():
            result.errors.append(f"symlink not allowed: {rel}")
        elif item.suffix == ".py" and item.is_file():
            _check_python(item, rel, result)

    if (skill_dir / ".source").exists() and not any(
        (skill_dir / n).is_file() for n in LICENSE_NAMES
    ):
        result.errors.append("vendored skill (.source present) has no LICENSE file")

    return result


__all__ = [
    "MAX_BODY_LINES",
    "MIN_DESCRIPTION_CHARS",
    "RESOURCE_DIRS",
    "SkillValidation",
    "referenced_paths",
    "validate_skill_dir",
]

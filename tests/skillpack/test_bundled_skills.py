"""Every bundled skill loads through the platform runtime and passes validation."""

from __future__ import annotations

from pathlib import Path

import pytest
import tomllib

from kairo.assistant.contracts import TOOL_CATALOG
from kairo.skillpack import SkillPack, validate_skill_dir
from kairo.skillpack.frontmatter import (
    parse_summary,
    parse_triggers,
    read_skill_document,
)
from kairo.skillpack.pack import bundled_skills_dir, iter_skill_dirs
from kairo.skills.loader import discover_skills, load_skill_directory
from kairo.skills.parser import SkillParser

from .conftest import SKILLS_DIR

REQUIRED = {
    "video-editing",
    "captions-subtitles",
    "social-media-manager",
    "content-creation",
    "thumbnails-and-graphics",
    "web-research",
    "resource-gathering",
    "screen-teaching",
    "explain-with-visuals",
    "windows-power-user",
    "file-organizer",
    "documents-office",
    "email-and-calendar",
    "meeting-notes",
    "coding-delegation",
    "data-analysis-and-charts",
    "presentation-builder",
    "shopping-research",
    "travel-planning",
    "learning-tutor",
    "model-management",
    "repo-install",
}
SKILL_DIRS = sorted(iter_skill_dirs(SKILLS_DIR))
PERMISSIVE = {
    "MIT",
    "MIT-0",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "CC-BY-4.0",
    "CC0-1.0",
}


def test_bundled_dir_is_found() -> None:
    assert bundled_skills_dir() == SKILLS_DIR


def test_required_skills_present() -> None:
    assert REQUIRED <= {d.name for d in SKILL_DIRS}


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=lambda p: p.name)
def test_skill_parses_and_validates(skill_dir: Path) -> None:
    doc = read_skill_document(skill_dir)
    manifest = SkillParser().parse_frontmatter(
        doc.frontmatter, markdown_content=doc.body
    )
    assert manifest.name == skill_dir.name
    loaded = load_skill_directory(skill_dir)
    assert loaded.name == skill_dir.name
    assert loaded.description == doc.frontmatter["description"]
    assert loaded.markdown_content.strip()

    result = validate_skill_dir(skill_dir, min_description_chars=150)
    assert result.ok, result.errors
    assert not result.warnings, result.warnings
    assert result.allowed_tools and set(result.allowed_tools) <= set(TOOL_CATALOG)


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=lambda p: p.name)
def test_skill_metadata_for_routing(skill_dir: Path) -> None:
    fm = read_skill_document(skill_dir).frontmatter
    meta = fm["metadata"]
    assert all(isinstance(v, str) for v in meta.values()), "spec: string values"
    assert len(parse_triggers(meta)) >= 8
    summary = parse_summary(meta)
    assert 60 <= len(summary) <= 600  # prompt.py truncates at 600
    assert fm["license"] in PERMISSIVE


def test_platform_discovery_finds_all_bundled() -> None:
    names = {m.name for m in discover_skills(SKILLS_DIR)}
    assert {d.name for d in SKILL_DIRS} <= names


def test_pack_loads_bundled_only_from_kairo() -> None:
    pack = SkillPack.load(include_user=False)
    assert set(pack.names()) == {d.name for d in SKILL_DIRS}
    entry = pack.get("video-editing")
    assert entry is not None and entry.bundled and entry.source == "kairo"
    assert "scripts/video.py" in entry.resources()["scripts"]
    assert "overlay.draw" in pack.get("screen-teaching").allowed_tools


def test_scripts_referenced_by_summaries_exist() -> None:
    for skill_dir in SKILL_DIRS:
        summary = parse_summary(read_skill_document(skill_dir).frontmatter["metadata"])
        for word in summary.replace(",", " ").split():
            if word.startswith("skills/") and word.endswith(".py"):
                assert (SKILLS_DIR.parent / word).is_file(), word


def test_no_vendored_skill_without_license() -> None:
    catalog = tomllib.loads((SKILLS_DIR / "external.toml").read_text("utf-8"))
    for entry in catalog["skill"]:
        if entry["vendored"]:
            folder = SKILLS_DIR / entry["name"]
            assert any((folder / n).is_file() for n in ("LICENSE", "LICENSE.txt"))
            assert entry["license"] in PERMISSIVE
    for skill_dir in SKILL_DIRS:
        if (skill_dir / ".source").exists():
            assert validate_skill_dir(skill_dir).ok

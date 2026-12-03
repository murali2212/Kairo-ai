"""Schema and license rules for skills/external.toml and CATALOG.md."""

from __future__ import annotations

import re

import tomllib

from .conftest import SKILLS_DIR

PERMISSIVE = {
    "MIT",
    "MIT-0",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "CC-BY-4.0",
    "CC0-1.0",
}
KNOWN = PERMISSIVE | {"none", "AGPL-3.0", "GPL-3.0", "proprietary"}
FIELDS = {
    "name",
    "source",
    "license",
    "install",
    "recommended",
    "vendored",
    "domain",
    "purpose",
    "notes",
}
_INSTALL = re.compile(
    r"^(kairo skill install (hermes|openclaw):[a-z0-9-]+(/[a-z0-9-]+)?"
    r"|kairo skill install github:[<>a-z0-9-]+ --url https://github\.com/[\w.-]+/[\w.-]+"
    r"|clawhub install .+)$"
)


def _catalog() -> dict:
    return tomllib.loads((SKILLS_DIR / "external.toml").read_text("utf-8"))


def test_schema() -> None:
    data = _catalog()
    assert data["schema_version"] == 1
    entries = data["skill"]
    assert len(entries) >= 15
    for e in entries:
        assert set(e) == FIELDS, e["name"]
        assert isinstance(e["recommended"], bool) and isinstance(e["vendored"], bool)
        assert e["source"].startswith("https://github.com/")
        assert e["license"] in KNOWN, e["license"]
        assert _INSTALL.match(e["install"]), e["install"]
        assert e["purpose"] and e["notes"]


def test_license_rules() -> None:
    for e in _catalog()["skill"]:
        if e["recommended"] or e["vendored"]:
            assert e["license"] in PERMISSIVE, e["name"]
        if e["license"] not in PERMISSIVE:
            assert not e["vendored"] and not e["recommended"]


def test_install_source_matches_repo() -> None:
    for e in _catalog()["skill"]:
        if "--url" in e["install"]:
            assert e["install"].endswith(e["source"])
        if e["install"].startswith("kairo skill install hermes:"):
            assert e["source"].endswith("NousResearch/hermes-agent")


def test_catalog_md_lists_every_bundled_and_external_skill() -> None:
    text = (SKILLS_DIR / "CATALOG.md").read_text("utf-8")
    for d in SKILLS_DIR.iterdir():
        if (d / "SKILL.md").is_file():
            assert f"`{d.name}`" in text
    for e in _catalog()["skill"]:
        assert e["license"] in text

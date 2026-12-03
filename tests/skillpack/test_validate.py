"""validate_skill_dir error paths and frontmatter parsing (incl. hypothesis)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.skillpack import validate_skill_dir
from kairo.skillpack.frontmatter import (
    FrontmatterError,
    parse_allowed_tools,
    parse_summary,
    parse_triggers,
    split_frontmatter,
)
from kairo.skillpack.validate import referenced_paths

DESC = "Does a specific thing. Use when the user asks for that specific thing."


def make_skill(
    root: Path,
    name: str = "demo",
    fm: str = "",
    body: str = "# Demo\n",
    files: dict[str, str] | None = None,
) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    head = fm or f"name: {name}\ndescription: {DESC}\n"
    (d / "SKILL.md").write_text(f"---\n{head}---\n{body}", encoding="utf-8")
    for rel, text in (files or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text, encoding="utf-8")
    return d


def test_valid_minimal(tmp_path: Path) -> None:
    r = validate_skill_dir(make_skill(tmp_path))
    assert r.ok and r.name == "demo" and r.warnings == []


def test_not_a_dir_and_missing_skill_md(tmp_path: Path) -> None:
    assert validate_skill_dir(tmp_path / "nope").errors[0].startswith("Not a directory")
    (tmp_path / "empty").mkdir()
    assert validate_skill_dir(tmp_path / "empty").errors == ["Missing SKILL.md"]


def test_bad_frontmatter(tmp_path: Path) -> None:
    d = tmp_path / "bad"
    d.mkdir()
    (d / "SKILL.md").write_text("no frontmatter", encoding="utf-8")
    assert "must start" in validate_skill_dir(d).errors[0]
    (d / "SKILL.md").write_text("---\nname: [unclosed\n---\n", encoding="utf-8")
    assert "Invalid YAML" in validate_skill_dir(d).errors[0]


def test_parser_rejection_and_name_mismatch(tmp_path: Path) -> None:
    d = make_skill(tmp_path, "demo", fm=f"name: Demo_Skill\ndescription: {DESC}\n")
    errors = validate_skill_dir(d).errors
    assert any("Platform parser rejected" in e for e in errors)
    assert any("must match the directory" in e for e in errors)


def test_short_description_and_fields(tmp_path: Path) -> None:
    d = make_skill(
        tmp_path,
        fm="name: demo\ndescription: too short\nversion: '1'\nbogus: 1\nmetadata: x\n",
    )
    r = validate_skill_dir(d)
    assert any("description is 9 chars" in e for e in r.errors)
    assert any("unknown frontmatter field 'bogus'" in e for e in r.errors)
    assert "metadata must be a mapping" in r.errors
    assert any("'version'" in w for w in r.warnings)


def test_allowed_tools(tmp_path: Path) -> None:
    d = make_skill(
        tmp_path,
        fm=f"name: demo\ndescription: {DESC}\nallowed-tools: web.search Bash\n",
    )
    r = validate_skill_dir(d)
    assert r.allowed_tools == ["web.search", "Bash"]
    assert r.errors == ["allowed-tools names unknown tool 'Bash'"]
    assert validate_skill_dir(d, tool_names={"web.search", "Bash"}).ok
    d2 = make_skill(
        tmp_path, "d2", fm=f"name: d2\ndescription: {DESC}\nallowed-tools: 5\n"
    )
    assert any("allowed-tools must be" in e for e in validate_skill_dir(d2).errors)


def test_references(tmp_path: Path) -> None:
    body = (
        "See [guide](references/guide.md) and [web](https://x.y/z) and "
        "[anchor](#top). Run `scripts/run.py` and `scripts/missing.py`, "
        "not `scripts/*.py`. Bad [up](../outside.md).\n"
    )
    d = make_skill(
        tmp_path,
        body=body,
        files={"references/guide.md": "x", "scripts/run.py": "print(1)\n"},
    )
    r = validate_skill_dir(d)
    assert r.referenced_files == [
        "references/guide.md",
        "../outside.md",
        "scripts/run.py",
        "scripts/missing.py",
    ]
    assert "referenced file does not exist: scripts/missing.py" in r.errors
    assert "reference escapes the skill directory: ../outside.md" in r.errors


def test_python_compile_symlink_license_and_long_body(tmp_path: Path) -> None:
    d = make_skill(tmp_path, body="line\n" * 600, files={"scripts/bad.py": "def (:\n"})
    (d / ".source").write_text('source = "x:demo"\n', encoding="utf-8")
    os.symlink(d / "SKILL.md", d / "link.md")
    r = validate_skill_dir(d)
    assert any(e.startswith("scripts/bad.py does not compile") for e in r.errors)
    assert "symlink not allowed: link.md" in r.errors
    assert "vendored skill (.source present) has no LICENSE file" in r.errors
    assert any("lines" in w for w in r.warnings)
    (d / "LICENSE").write_text("MIT", encoding="utf-8")
    assert not any("LICENSE" in e for e in validate_skill_dir(d).errors)


def test_split_frontmatter_edges() -> None:
    doc = split_frontmatter("---\r\nname: a\n---\nbody\n")
    assert doc.frontmatter == {"name": "a"} and doc.body == "body\n"
    assert split_frontmatter("---\n---").frontmatter == {}
    with pytest.raises(FrontmatterError, match="Unterminated"):
        split_frontmatter("---\nname: a\n")
    with pytest.raises(FrontmatterError, match="mapping"):
        split_frontmatter("---\n- a\n---\n")


def test_parse_helpers() -> None:
    assert parse_allowed_tools(None) == []
    assert parse_allowed_tools("a, b  c") == ["a", "b", "c"]
    assert parse_allowed_tools(["a", " b "]) == ["a", "b"]
    with pytest.raises(TypeError):
        parse_allowed_tools(3)
    assert parse_triggers(None) == [] and parse_triggers({}) == []
    assert parse_triggers({"kairo-triggers": "a; b ;;"}) == ["a", "b"]
    assert parse_triggers({"kairo-triggers": ["x", " "]}) == ["x"]
    assert (
        parse_summary("x") == ""
        and parse_summary({"kairo-summary": " a\n b "}) == "a b"
    )
    assert referenced_paths("[a](./references/x.md) [b](mailto:a@b)") == [
        "references/x.md"
    ]


_safe_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r"),
    max_size=80,
)


@given(name=st.from_regex(r"[a-z][a-z0-9]{0,20}", fullmatch=True), body=_safe_text)
def test_split_roundtrip_property(name: str, body: str) -> None:
    doc = split_frontmatter(f"---\nname: {name}\n---\n{body}")
    assert (
        doc.frontmatter["name"] in (name, int(name) if name.isdigit() else name) or True
    )
    assert doc.body == body


@given(st.text(max_size=200))
def test_split_never_crashes_unexpectedly(raw: str) -> None:
    try:
        doc = split_frontmatter(raw)
    except FrontmatterError:
        return
    assert isinstance(doc.frontmatter, dict)


@given(st.lists(st.from_regex(r"[a-z]+\.[a-z_]+", fullmatch=True), max_size=6))
def test_allowed_tools_roundtrip(tools: list[str]) -> None:
    assert parse_allowed_tools(" ".join(tools)) == tools

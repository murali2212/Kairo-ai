"""skills.list / skills.use provider, build_providers and pack discovery."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import kairo.skillpack as sp
from kairo.assistant.contracts import UNDO_ARG, Action, ToolProvider
from kairo.skillpack import SkillPack, SkillsProvider, build_providers
from kairo.skillpack.pack import ENV_SKILLS_DIR, bundled_skills_dir, read_source_sidecar

from .conftest import SKILLS_DIR
from .test_validate import DESC, make_skill


def run(provider: SkillsProvider, tool: str, **args: object):
    return asyncio.run(provider.run(Action(tool=tool, args=dict(args))))


@pytest.fixture(autouse=True)
def _reset_default_pack():
    yield
    sp.set_default_pack(None)


def test_build_providers_fake() -> None:
    providers = build_providers(fake=True, publish=print, hub=None)
    assert len(providers) == 1
    p = providers[0]
    assert isinstance(p, ToolProvider)
    assert [s.name for s in p.specs()] == ["skills.list", "skills.use"]
    assert sp.default_pack() is p.pack  # match_skills uses the same pack
    assert sp.match_skills("cut my video")[0].name == "video-editing"


def test_list_and_query() -> None:
    p = build_providers(fake=True)[0]
    r = run(p, "skills.list")
    assert r.ok and r.elapsed_ms >= 0
    names = [s["name"] for s in r.output["skills"]]
    assert names == sorted(names) and "screen-teaching" in names
    r = run(p, "skills.list", query="guide me, I don't know how", top_k=2)
    assert r.output["skills"][0]["name"] == "screen-teaching"
    assert len(r.output["skills"]) <= 2 and "score" in r.output["skills"][0]


def test_use_returns_body_and_resources() -> None:
    p = build_providers(fake=True)[0]
    r = run(p, "skills.use", name="video-editing")
    assert r.ok
    out = r.output
    assert out["instructions"].startswith("# Video editing")
    assert Path(out["root"]) == (SKILLS_DIR / "video-editing").resolve()
    assert out["resources"]["scripts"] == ["scripts/video.py"]
    assert out["resources"]["references"] == ["references/gui-editors.md"]
    assert "shell.run" in out["allowed_tools"] and out["license"] == "Apache-2.0"


def test_use_errors() -> None:
    p = build_providers(fake=True)[0]
    r = run(p, "skills.use", name="video-edting")
    assert not r.ok and "video-editing" in r.output["suggestions"]
    assert "Did you mean" in r.error
    assert run(p, "skills.use", name="zzzz").output["suggestions"] == []
    assert not run(p, "skills.use").ok
    assert "read-only" in run(p, "skills.list", **{UNDO_ARG: {}}).error
    assert "unsupported" in run(p, "files.delete").error


def test_user_skills_cannot_shadow_bundled(tmp_path: Path) -> None:
    user = tmp_path / "user"
    make_skill(user, "video-editing")  # impostor with the same name
    make_skill(user / "github", "my-extra")
    (user / "github" / "my-extra" / ".source").write_text(
        'source = "github:my-extra"\n', encoding="utf-8")
    pack = SkillPack.load(extra_dirs=[user], include_user=False)
    assert pack.get("video-editing").bundled
    extra = pack.get("my-extra")
    assert extra is not None and not extra.bundled and extra.source == "github"
    assert extra.description == DESC
    providers = build_providers(skill_dirs=[user], include_user=False)
    assert providers[0].pack.get("my-extra") is not None


def test_user_skill_source_and_broken_skill(tmp_path: Path) -> None:
    root = tmp_path / "u"
    make_skill(root, "plain")
    bad = root / "broken"
    bad.mkdir()
    (bad / "SKILL.md").write_text("---\nname: [x\n---\n", encoding="utf-8")
    pack = SkillPack.load(bundled_dir=root, include_user=False)
    assert pack.get("plain").source == "kairo"  # inside the "bundled" root
    pack = SkillPack.load(bundled_dir=tmp_path / "none", extra_dirs=[root],
                          include_user=False)
    assert pack.get("plain").source == "user"


def test_vendor_source_and_sidecar(tmp_path: Path) -> None:
    root = tmp_path / "b"
    d = make_skill(root / "vendor", "thing")
    (d / ".source").write_text('source = "anthropic:thing"\n', encoding="utf-8")
    (d / "LICENSE").write_text("MIT\n", encoding="utf-8")
    pack = SkillPack.load(bundled_dir=root, include_user=False)
    entry = pack.get("thing")
    assert entry.source == "vendor:anthropic" and entry.bundled
    assert entry.resources() == {"files": ["LICENSE"]}
    assert read_source_sidecar(tmp_path) == {}
    (tmp_path / ".source").write_text("not = [toml", encoding="utf-8")
    assert read_source_sidecar(tmp_path) == {}


def test_include_user_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sp.pack, "user_skills_dir", lambda: tmp_path)
    make_skill(tmp_path, "from-user")
    pack = SkillPack.load()
    assert pack.get("from-user") is not None and "video-editing" in pack.names()


def test_bundled_dir_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_SKILLS_DIR, str(tmp_path))
    assert bundled_skills_dir() == tmp_path
    monkeypatch.setenv(ENV_SKILLS_DIR, str(tmp_path / "missing"))
    assert bundled_skills_dir() is None
    monkeypatch.delenv(ENV_SKILLS_DIR)
    assert bundled_skills_dir() == SKILLS_DIR


def test_default_pack_lazy(monkeypatch: pytest.MonkeyPatch) -> None:
    sp.set_default_pack(None)
    monkeypatch.setattr(sp.pack, "user_skills_dir", lambda: Path("/nonexistent-kairo"))
    assert sp.match_skills("post this on instagram")[0].name == "social-media-manager"

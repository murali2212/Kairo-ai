"""Smoke test that the tmp_kairo_home fixture works."""

from __future__ import annotations

from pathlib import Path

from kairo.core import config as config_mod


def test_fixture_redirects_default_config_dir(tmp_kairo_home: Path) -> None:
    assert config_mod.DEFAULT_CONFIG_DIR == tmp_kairo_home
    assert tmp_kairo_home.exists()
    assert (tmp_kairo_home / ".state").exists()
    assert (tmp_kairo_home / ".state" / "models").exists()


def test_fixture_redirects_config_path(tmp_kairo_home: Path) -> None:
    assert config_mod.DEFAULT_CONFIG_PATH == tmp_kairo_home / "config.toml"

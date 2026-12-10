"""Tests for the config loader (scone.config)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scone.config import (
    LIBRARY_ROOT_ENV_VAR,
    AppConfig,
    default_library_root,
    load_config,
    save_config,
)
from scone.errors import ConfigError


def test_missing_config_file_gives_defaults(tmp_path: Path):
    config = load_config(tmp_path / "nope.json", environ={})
    assert config.library_root == default_library_root()
    assert config.db_path == default_library_root() / "scone.db"


def test_config_file_sets_library_root_and_default_db(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"library_root": str(tmp_path / "lib")}), encoding="utf-8")
    config = load_config(path, environ={})
    assert config.library_root == tmp_path / "lib"
    assert config.db_path == tmp_path / "lib" / "scone.db"


def test_config_file_may_set_db_path(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"library_root": str(tmp_path / "lib"), "db_path": str(tmp_path / "x.db")}),
        encoding="utf-8",
    )
    assert load_config(path, environ={}).db_path == tmp_path / "x.db"


def test_environment_variable_overrides_config_file(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"library_root": str(tmp_path / "lib")}), encoding="utf-8")
    config = load_config(path, environ={LIBRARY_ROOT_ENV_VAR: str(tmp_path / "env-lib")})
    assert config.library_root == tmp_path / "env-lib"
    assert config.db_path == tmp_path / "env-lib" / "scone.db"


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"library_root": 5}'])
def test_bad_config_file_gives_plain_language_error(tmp_path: Path, content: str):
    path = tmp_path / "config.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError) as info:
        load_config(path, environ={})
    assert str(path) in info.value.user_message


def test_save_then_load_round_trip(tmp_path: Path):
    path = tmp_path / "sub" / "config.json"
    original = AppConfig(library_root=tmp_path / "lib", db_path=tmp_path / "lib" / "scone.db")
    save_config(original, path)
    assert load_config(path, environ={}) == original

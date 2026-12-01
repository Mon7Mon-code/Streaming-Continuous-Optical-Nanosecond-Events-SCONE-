"""Application settings: where the library and database live.

Settings come from, in order of priority:

1. the ``SCONE_LIBRARY_ROOT`` environment variable (library root only);
2. a JSON config file (see :func:`default_config_path`), for example::

       {"library_root": "D:/SCONE-library", "db_path": "D:/SCONE-library/scone.db"}

3. built-in defaults: ``~/SCONE-library`` with ``scone.db`` inside it.

``db_path`` is optional; by default the database sits inside the library root so the whole
library (files, sidecars and database) moves together.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from scone.errors import ConfigError

LIBRARY_ROOT_ENV_VAR = "SCONE_LIBRARY_ROOT"
DATABASE_FILENAME = "scone.db"


@dataclass(frozen=True)
class AppConfig:
    """Resolved settings.

    Attributes:
        library_root: Folder that holds the stored recordings.
        db_path: The SQLite catalogue file.
    """

    library_root: Path
    db_path: Path


def default_library_root() -> Path:
    return Path.home() / "SCONE-library"


def default_config_path(environ: Mapping[str, str] | None = None) -> Path:
    """Where the config file lives on this computer.

    Windows: ``%APPDATA%\\SCONE\\config.json``. Elsewhere: ``$XDG_CONFIG_HOME/scone/config.json``
    or ``~/.config/scone/config.json``.
    """
    env = os.environ if environ is None else environ
    if sys.platform.startswith("win") and env.get("APPDATA"):
        return Path(env["APPDATA"]) / "SCONE" / "config.json"
    base = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else Path.home() / ".config"
    return base / "scone" / "config.json"


def load_config(
    config_path: Path | None = None, environ: Mapping[str, str] | None = None
) -> AppConfig:
    """Read the settings. A missing config file is fine (defaults are used).

    Args:
        config_path: Config file to read; defaults to :func:`default_config_path`.
        environ: Environment variables (defaults to ``os.environ``; tests pass a dict).

    Raises:
        ConfigError: the file exists but is not valid JSON or has values of the wrong type.
    """
    env = os.environ if environ is None else environ
    path = config_path or default_config_path(env)

    data: dict[str, object] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(
                f"The SCONE settings file could not be read: {path}. "
                "Fix or delete it and start SCONE again.",
                detail=str(exc),
            ) from exc
        if not isinstance(loaded, dict):
            raise ConfigError(f"The SCONE settings file {path} must contain a JSON object.")
        data = loaded

    for key in ("library_root", "db_path"):
        if key in data and not isinstance(data[key], str):
            raise ConfigError(f'In the SCONE settings file {path}, "{key}" must be a text path.')

    library_root = Path(str(data.get("library_root") or default_library_root()))
    if env.get(LIBRARY_ROOT_ENV_VAR):
        library_root = Path(env[LIBRARY_ROOT_ENV_VAR])

    db_text = data.get("db_path")
    db_path = Path(str(db_text)) if db_text else library_root / DATABASE_FILENAME
    return AppConfig(library_root=library_root.expanduser(), db_path=db_path.expanduser())


def save_config(config: AppConfig, config_path: Path | None = None) -> Path:
    """Write the settings to the config file (creating its folder). Returns the file path."""
    path = config_path or default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = {"library_root": str(config.library_root), "db_path": str(config.db_path)}
    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(json.dumps(content, indent=2), encoding="utf-8")
    os.replace(temp_path, path)
    return path

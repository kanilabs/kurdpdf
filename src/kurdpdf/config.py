"""Configuration: defaults < config file < command-line flags (PRD FR-94).

The file is TOML at ``$KURDPDF_CONFIG``, else ``$XDG_CONFIG_HOME/kurdpdf/config.toml``
(``%APPDATA%\\kurdpdf\\config.toml`` on Windows). Unknown sections or keys are an error.
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from .errors import ConfigError

VIEWS = ("table", "console", "pprint")


@dataclass(slots=True)
class OutputConfig:
    formats: list[str] = field(default_factory=lambda: ["txt"])
    dir: str | None = None  # None: next to the input file
    overwrite: bool = False
    page_separators: bool = False
    compact: bool = False


@dataclass(slots=True)
class ConsoleConfig:
    view: str = "table"
    color: bool = True


@dataclass(slots=True)
class LimitsConfig:
    max_pages: int | None = None
    max_file_mb: float | None = None


@dataclass(slots=True)
class AtlasConfig:
    font_dirs: list[str] = field(default_factory=list)  # reference fonts for `atlas build` (phase 2)


@dataclass(slots=True)
class Config:
    output: OutputConfig = field(default_factory=OutputConfig)
    console: ConsoleConfig = field(default_factory=ConsoleConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    atlas: AtlasConfig = field(default_factory=AtlasConfig)
    source: str | None = None  # file the values came from


def config_path() -> Path:
    if env := os.environ.get("KURDPDF_CONFIG"):
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "kurdpdf" / "config.toml"


def _check_type(section: str, key: str, value, default) -> None:
    expected = type(default) if default is not None else None
    ok = (
        (expected is None and isinstance(value, (int, float, str)))
        or (expected is bool and isinstance(value, bool))
        or (expected in (int, float) and isinstance(value, (int, float)) and not isinstance(value, bool))
        or (expected is str and isinstance(value, str))
        or (expected is list and isinstance(value, list) and all(isinstance(v, str) for v in value))
    )
    if not ok:
        raise ConfigError(f"config [{section}] {key}: wrong type {type(value).__name__}")


def load_config(path: Path | None = None) -> Config:
    """Read the config file if it exists; a missing default file just gives defaults."""
    explicit = path is not None or "KURDPDF_CONFIG" in os.environ
    path = path or config_path()
    cfg = Config()
    if not path.exists():
        if explicit:
            raise ConfigError(f"config file not found: {path}")
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    sections = {f.name for f in fields(cfg) if f.name != "source"}
    for section, values in data.items():
        if section not in sections or not isinstance(values, dict):
            raise ConfigError(f"{path}: unknown section [{section}]")
        target = getattr(cfg, section)
        known = {f.name: getattr(target, f.name) for f in fields(target)}
        for key, value in values.items():
            if key not in known:
                raise ConfigError(f"{path}: unknown key [{section}] {key}")
            _check_type(section, key, value, known[key])
            setattr(target, key, value)
    if cfg.console.view not in VIEWS:
        raise ConfigError(f"{path}: [console] view must be one of {', '.join(VIEWS)}")
    from .converters import FORMATS

    bad = [f for f in cfg.output.formats if f not in (*FORMATS, "all")]
    if bad:
        raise ConfigError(f"{path}: [output] formats: unknown {bad}; available: {', '.join(FORMATS)}, all")
    cfg.source = str(path)
    return cfg

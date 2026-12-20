"""Typed settings: defaults shipped with the package, overridden per user (build plan 0.2).

Defaults live in ``default_settings.toml`` next to this module. A user file
(``%APPDATA%/colcount/settings.toml`` on Windows, ``$XDG_CONFIG_HOME/colcount``
or ``~/.config/colcount`` elsewhere, or the path in ``COLCOUNT_SETTINGS``)
overrides any subset of keys. Unknown keys and wrong types raise
:class:`SettingsError` naming the file and the key.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, get_type_hints

ENV_SETTINGS = "COLCOUNT_SETTINGS"


class SettingsError(ValueError):
    """A settings file is unreadable or contains an invalid key or value."""


@dataclass(frozen=True)
class PathsSettings:
    data_root: str = ""


@dataclass(frozen=True)
class DevicesSettings:
    com_port: str = ""
    camera_serial: str = ""
    allow_simulation: bool = True


@dataclass(frozen=True)
class RunSettings:
    settle_delay_s: float = 0.5
    review_sample_fraction: float = 0.1


@dataclass(frozen=True)
class QcSettings:
    tntc_count: int = 1000
    tntc_coverage: float = 0.5
    merged_fraction: float = 0.2
    focus_fraction: float = 0.7
    saturated_fraction: float = 0.01
    min_colony_diameter_mm: float = 0.3


@dataclass(frozen=True)
class LoggingSettings:
    level: str = "INFO"
    max_bytes: int = 5_000_000
    backup_count: int = 10


@dataclass(frozen=True)
class Settings:
    paths: PathsSettings = field(default_factory=PathsSettings)
    devices: DevicesSettings = field(default_factory=DevicesSettings)
    run: RunSettings = field(default_factory=RunSettings)
    qc: QcSettings = field(default_factory=QcSettings)
    logging: LoggingSettings = field(default_factory=LoggingSettings)

    @property
    def data_root(self) -> Path:
        """The data root as a path; ``~/colcount-data`` when not set."""
        if self.paths.data_root:
            return Path(self.paths.data_root).expanduser()
        return Path.home() / "colcount-data"


_RANGES: dict[str, tuple[float, float]] = {
    "run.settle_delay_s": (0.0, 10.0),
    "run.review_sample_fraction": (0.0, 1.0),
    "qc.tntc_count": (1, 100_000),
    "qc.tntc_coverage": (0.0, 1.0),
    "qc.merged_fraction": (0.0, 1.0),
    "qc.focus_fraction": (0.0, 1.0),
    "qc.saturated_fraction": (0.0, 1.0),
    "qc.min_colony_diameter_mm": (0.0, 10.0),
    "logging.max_bytes": (1_000, 1_000_000_000),
    "logging.backup_count": (0, 1000),
}
_CHOICES: dict[str, tuple[str, ...]] = {
    "logging.level": ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
}


def user_settings_path() -> Path:
    """Location of the per-user override file."""
    env = os.environ.get(ENV_SETTINGS)
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "colcount" / "settings.toml"


def _read_toml(text: str, source: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise SettingsError(f"{source}: not valid TOML: {exc}") from exc


def _check_value(key: str, value: Any, expected: type[Any], source: str) -> Any:
    # bool is a subclass of int: reject it explicitly for numeric fields.
    if expected is float and isinstance(value, int) and not isinstance(value, bool):
        value = float(value)
    if (isinstance(value, bool) and expected is not bool) or not isinstance(value, expected):
        raise SettingsError(
            f"{source}: '{key}' must be {expected.__name__}, got {type(value).__name__} ({value!r})"
        )
    if key in _RANGES:
        lo, hi = _RANGES[key]
        if not lo <= value <= hi:
            raise SettingsError(f"{source}: '{key}' = {value!r} is outside {lo} to {hi}")
    if key in _CHOICES and value not in _CHOICES[key]:
        raise SettingsError(f"{source}: '{key}' = {value!r} must be one of {_CHOICES[key]}")
    return value


def _merge(base: Settings, data: dict[str, Any], source: str) -> Settings:
    sections: dict[str, Any] = {}
    hints = get_type_hints(Settings)
    for section, values in data.items():
        if section not in hints:
            raise SettingsError(f"{source}: unknown section [{section}]")
        if not isinstance(values, dict):
            raise SettingsError(f"{source}: [{section}] must be a table")
        current = getattr(base, section)
        field_types = get_type_hints(type(current))
        changes: dict[str, Any] = {}
        for key, value in values.items():
            if key not in field_types:
                raise SettingsError(f"{source}: unknown key '{section}.{key}'")
            changes[key] = _check_value(f"{section}.{key}", value, field_types[key], source)
        sections[section] = dataclasses.replace(current, **changes)
    return dataclasses.replace(base, **sections)


def load_defaults() -> Settings:
    """Settings from the defaults file shipped with the package."""
    text = resources.files("colcount.app").joinpath("default_settings.toml").read_text("utf-8")
    return _merge(Settings(), _read_toml(text, "default_settings.toml"), "default_settings.toml")


def load_settings(path: Path | None = None) -> Settings:
    """Defaults overridden by the user file. A missing user file gives the defaults."""
    settings = load_defaults()
    path = path if path is not None else user_settings_path()
    if not path.exists():
        return settings
    try:
        text = path.read_text("utf-8")
    except OSError as exc:
        raise SettingsError(f"{path}: cannot read: {exc}") from exc
    return _merge(settings, _read_toml(text, str(path)), str(path))

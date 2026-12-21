"""Library of imaging profiles (build plan 7.1): defaults per medium plus saved ones.

Saved profiles live in ``profiles.json`` in the data root, so they travel with
the data and every PC sees the same set. The built-in defaults (clear agar:
backlight; opaque agar: darkfield + top light; PFU: backlight) cannot be
overwritten or deleted; save a copy under a new name instead.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from colcount.acquisition.profile import DEFAULT_PROFILES, ImagingProfile

LIBRARY_FILE = "profiles.json"
DEFAULT_FOR_MEDIUM = {"clear": "clear agar", "opaque": "opaque agar", "PFU": "PFU"}


class ProfileError(ValueError):
    pass


class ProfileLibrary:
    def __init__(self, data_root: Path) -> None:
        self.path = data_root / LIBRARY_FILE

    def _saved(self) -> dict[str, ImagingProfile]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text("utf-8"))
            return {d["name"]: ImagingProfile.from_dict(d) for d in data.get("profiles", [])}
        except (ValueError, KeyError, TypeError) as exc:
            raise ProfileError(f"{self.path}: {exc}") from exc

    def _write(self, saved: dict[str, ImagingProfile]) -> None:
        doc = {"profiles": [p.to_dict() for p in sorted(saved.values(), key=lambda p: p.name)]}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def names(self) -> list[str]:
        return list(DEFAULT_PROFILES) + sorted(
            n for n in self._saved() if n not in DEFAULT_PROFILES
        )

    def get(self, name: str) -> ImagingProfile:
        if name in DEFAULT_PROFILES:
            return DEFAULT_PROFILES[name]
        try:
            return self._saved()[name]
        except KeyError:
            raise ProfileError(f"no profile {name!r}") from None

    def all(self) -> list[ImagingProfile]:
        return [self.get(n) for n in self.names()]

    def save(self, profile: ImagingProfile) -> None:
        if not profile.name.strip():
            raise ProfileError("a profile needs a name")
        if profile.name in DEFAULT_PROFILES:
            raise ProfileError(f"{profile.name!r} is a built-in profile: save under a new name")
        saved = self._saved()
        saved[profile.name] = profile
        self._write(saved)

    def delete(self, name: str) -> None:
        if name in DEFAULT_PROFILES:
            raise ProfileError(f"{name!r} is a built-in profile")
        saved = self._saved()
        if name not in saved:
            raise ProfileError(f"no profile {name!r}")
        del saved[name]
        self._write(saved)

    @staticmethod
    def default_for(count_type: str, opaque: bool = False) -> ImagingProfile:
        if count_type == "PFU":
            return DEFAULT_PROFILES["PFU"]
        return DEFAULT_PROFILES["opaque agar" if opaque else "clear agar"]

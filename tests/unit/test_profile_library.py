"""Build plan 7.1: imaging profile library (defaults per medium, CRUD)."""

from __future__ import annotations

from pathlib import Path

import pytest

from colcount.acquisition.profile import ImagingProfile, ModeSetting
from colcount.acquisition.profile_library import ProfileError, ProfileLibrary


def test_defaults_per_medium() -> None:
    assert [m.mode for m in ProfileLibrary.default_for("CFU").modes] == ["BL"]
    assert [m.mode for m in ProfileLibrary.default_for("CFU", opaque=True).modes] == ["DF", "TOP"]
    assert [m.mode for m in ProfileLibrary.default_for("PFU").modes] == ["BL"]


def test_crud(tmp_path: Path) -> None:
    lib = ProfileLibrary(tmp_path)
    assert lib.names() == ["clear agar", "PFU", "opaque agar"]
    p = ImagingProfile("MH dim", (ModeSetting("BL", 3000.0, 2.0),))
    lib.save(p)
    assert lib.names()[-1] == "MH dim" and lib.get("MH dim") == p
    p2 = ImagingProfile("MH dim", (ModeSetting("BL", 2500.0),))
    lib.save(p2)  # update
    assert lib.get("MH dim") == p2
    assert ProfileLibrary(tmp_path).get("MH dim") == p2  # persisted
    assert len(lib.all()) == 4
    lib.delete("MH dim")
    assert "MH dim" not in lib.names()
    with pytest.raises(ProfileError):
        lib.delete("MH dim")
    with pytest.raises(ProfileError):
        lib.get("nope")


def test_builtins_protected_and_bad_file(tmp_path: Path) -> None:
    lib = ProfileLibrary(tmp_path)
    with pytest.raises(ProfileError, match="built-in"):
        lib.save(ImagingProfile("clear agar", (ModeSetting("BL", 1.0),)))
    with pytest.raises(ProfileError, match="built-in"):
        lib.delete("PFU")
    with pytest.raises(ProfileError, match="name"):
        lib.save(ImagingProfile(" ", (ModeSetting("BL", 1.0),)))
    (tmp_path / "profiles.json").write_text("{not json", "utf-8")
    with pytest.raises(ProfileError):
        lib.names()

"""Imaging profiles (architecture §3.2): which light modes, exposure and gain.

Release 1 uses single-mode backlight profiles; the model already holds several
modes so multi-mode capture (build plan 7.2) needs no schema change.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

#: Capture order that minimises flips: backlight (panel at 0°) first.
MODE_ORDER = {"BL": 0, "DF": 1, "TOP": 2}


@dataclass(frozen=True)
class ModeSetting:
    mode: str  # BL, DF or TOP
    exposure_us: float
    gain_db: float = 0.0
    colours: str = "W"  # TOP only
    frames: int = 1  # frames averaged

    @property
    def light(self) -> str:
        return f"TOP {self.colours}" if self.mode == "TOP" else self.mode


@dataclass(frozen=True)
class ImagingProfile:
    name: str
    modes: Sequence[ModeSetting] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.modes:
            raise ValueError("a profile needs at least one mode")
        for m in self.modes:
            if m.mode not in MODE_ORDER:
                raise ValueError(f"unknown mode {m.mode!r}")
            if m.frames < 1:
                raise ValueError("frames must be at least 1")

    def ordered(self) -> list[ModeSetting]:
        """Modes in capture order (first entry of the profile stays primary if it is BL)."""
        return sorted(self.modes, key=lambda m: MODE_ORDER[m.mode])

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "modes": [asdict(m) for m in self.modes]}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> ImagingProfile:
        return cls(d["name"], tuple(ModeSetting(**m) for m in d["modes"]))


DEFAULT_PROFILES = {
    "clear agar": ImagingProfile("clear agar", (ModeSetting("BL", 5000.0),)),
    "PFU": ImagingProfile("PFU", (ModeSetting("BL", 5000.0),)),
    "opaque agar": ImagingProfile(
        "opaque agar", (ModeSetting("DF", 40000.0, 6.0), ModeSetting("TOP", 20000.0, 0.0, "W"))
    ),
}

"""Plate layouts (build plan 8.1, 8.2, 8.4): spread plates, spot grids.

A :class:`GridLayout` is a template of spot circles on the plate, positions in
mm relative to the plate centre. Each spot can carry its own dilution and
sample, so one plate image gives one count (and one export row) per spot.

:func:`detect_grid` fits the template to an image: the spots show up as
patches of colony signal, so the template is shifted (and optionally scaled)
to where the smoothed colony signal is highest. Empty spots (high dilutions)
then still land in the right place because the grid moves as a whole.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from colcount.analysis.measure import Colony

if TYPE_CHECKING:
    from colcount.analysis.spiral import SpiralLayout

ROW_NAMES = "ABCDEFGHIJKLMNOP"


@dataclass(frozen=True)
class Spot:
    name: str
    x_mm: float  # relative to the plate centre, + right
    y_mm: float  # + down (image rows)
    diameter_mm: float
    dilution_exp: int | None = None  # None: the plate's dilution
    sample: str = ""  # empty: the plate's condition

    def to_px(self, center_px: tuple[float, float], um_per_px: float) -> tuple[float, float, float]:
        """``(x, y, radius)`` in image pixels."""
        k = 1000.0 / um_per_px
        return center_px[0] + self.x_mm * k, center_px[1] + self.y_mm * k, self.diameter_mm * k / 2


@dataclass(frozen=True)
class GridLayout:
    """Rows x columns of spots; a row is usually a sample, a column a dilution."""

    name: str
    rows: int
    cols: int
    pitch_x_mm: float = 12.0
    pitch_y_mm: float = 12.0
    spot_diameter_mm: float = 8.0
    offset_mm: tuple[float, float] = (0.0, 0.0)
    column_dilutions: Sequence[int] = ()  # dilution exponent per column, if any
    row_samples: Sequence[str] = ()  # sample label per row, if any
    #: Per-plate adjustments from the region editor: spot name -> Spot.
    overrides: Mapping[str, Spot] = field(default_factory=dict)
    kind: str = "grid"

    def __post_init__(self) -> None:
        if not 1 <= self.rows <= len(ROW_NAMES) or self.cols < 1:
            raise ValueError("a grid needs 1 to 16 rows and at least 1 column")
        if self.spot_diameter_mm <= 0 or self.pitch_x_mm <= 0 or self.pitch_y_mm <= 0:
            raise ValueError("spot diameter and pitch must be positive")
        if self.column_dilutions and len(self.column_dilutions) != self.cols:
            raise ValueError("one dilution per column is needed")
        if self.row_samples and len(self.row_samples) != self.rows:
            raise ValueError("one sample per row is needed")

    def spots(self) -> list[Spot]:
        out = []
        x0 = -(self.cols - 1) * self.pitch_x_mm / 2 + self.offset_mm[0]
        y0 = -(self.rows - 1) * self.pitch_y_mm / 2 + self.offset_mm[1]
        for r in range(self.rows):
            for c in range(self.cols):
                name = f"{ROW_NAMES[r]}{c + 1}"
                spot = Spot(
                    name,
                    x0 + c * self.pitch_x_mm,
                    y0 + r * self.pitch_y_mm,
                    self.spot_diameter_mm,
                    self.column_dilutions[c] if self.column_dilutions else None,
                    self.row_samples[r] if self.row_samples else "",
                )
                out.append(self.overrides.get(name, spot))
        return out

    def with_spot(self, spot: Spot) -> GridLayout:
        """A copy with one spot moved/resized (region editor)."""
        if spot.name not in {s.name for s in self.spots()}:
            raise ValueError(f"no spot {spot.name}")
        return replace(self, overrides={**self.overrides, spot.name: spot})

    def shifted(self, dx_mm: float, dy_mm: float) -> GridLayout:
        ox, oy = self.offset_mm
        moved = {
            n: replace(s, x_mm=s.x_mm + dx_mm, y_mm=s.y_mm + dy_mm)
            for n, s in self.overrides.items()
        }
        return replace(self, offset_mm=(ox + dx_mm, oy + dy_mm), overrides=moved)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["offset_mm"] = list(self.offset_mm)
        d["column_dilutions"] = list(self.column_dilutions)
        d["row_samples"] = list(self.row_samples)
        d["overrides"] = {n: asdict(s) for n, s in self.overrides.items()}
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> GridLayout:
        kw = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        kw["offset_mm"] = tuple(kw.get("offset_mm", (0.0, 0.0)))
        kw["column_dilutions"] = tuple(kw.get("column_dilutions", ()))
        kw["row_samples"] = tuple(kw.get("row_samples", ()))
        kw["overrides"] = {n: Spot(**s) for n, s in kw.get("overrides", {}).items()}
        return cls(**kw)


#: Templates offered by the setup screen.
GRID_TEMPLATES: dict[str, GridLayout] = {
    "6 x 6 spots (12 mm)": GridLayout("6 x 6 spots (12 mm)", 6, 6),
    "4 x 6 spots, dilutions 1-6": GridLayout(
        "4 x 6 spots, dilutions 1-6", 4, 6, column_dilutions=(1, 2, 3, 4, 5, 6)
    ),
    "3 x 3 spots (20 mm)": GridLayout("3 x 3 spots (20 mm)", 3, 3, 20.0, 20.0, 12.0),
}


def layout_from_dict(d: Mapping[str, Any] | None) -> GridLayout | SpiralLayout | None:
    """A stored layout definition: a spot grid, a spiral, or None for a spread plate."""
    if not d:
        return None
    kind = d.get("kind", "grid")
    if kind == "spiral":
        from colcount.analysis.spiral import SpiralLayout

        return SpiralLayout.from_dict(dict(d))
    if kind != "grid":
        return None
    return GridLayout.from_dict(d)


# ------------------------------------------------------------- detection
def detect_grid(
    signal: NDArray[np.floating[Any]],
    layout: GridLayout,
    center_px: tuple[float, float],
    um_per_px: float,
    search_mm: float = 6.0,
    step_mm: float = 0.5,
) -> GridLayout:
    """Shift ``layout`` so its spots sit on the colony signal (build plan 8.2).

    ``signal`` is the preprocessed image (colonies positive). The score of a
    shift is the summed signal inside all spot circles, computed on a smoothed,
    downsampled copy so the search stays fast.
    """
    factor = max(1, round(0.25 * 1000 / um_per_px))  # ~0.25 mm per cell
    small = signal[::factor, ::factor].astype(np.float32)
    small = np.clip(small, 0, None)
    um_small = um_per_px * factor
    k = 1000.0 / um_small
    cy, cx = center_px[1] / factor, center_px[0] / factor
    rows, cols = small.shape
    # Integral of a disc = disc filter applied once; sample it at spot centres.
    r = layout.spot_diameter_mm * k / 2
    rr = math.ceil(r)
    dy, dx = np.mgrid[-rr : rr + 1, -rr : rr + 1]
    disc = (dx * dx + dy * dy <= r * r).astype(np.float32)
    density = ndimage.convolve(small, disc, mode="constant")
    spots = layout.spots()
    # Start from no shift, and on a tie keep the smallest shift: a blank or
    # uniform plate scores 0 everywhere and must not be translated at all.
    best, best_score = (0.0, 0.0), -math.inf
    n = round(search_mm / step_mm)
    for iy in range(-n, n + 1):
        for ix in range(-n, n + 1):
            sx, sy = ix * step_mm, iy * step_mm
            score = 0.0
            for s in spots:
                px = round(cx + (s.x_mm + sx) * k)
                py = round(cy + (s.y_mm + sy) * k)
                if 0 <= py < rows and 0 <= px < cols:
                    score += float(density[py, px])
            closer = sx * sx + sy * sy < best[0] ** 2 + best[1] ** 2
            if score > best_score + 1e-6 or (abs(score - best_score) <= 1e-6 and closer):
                best, best_score = (sx, sy), max(score, best_score)
    return layout.shifted(*best)


# --------------------------------------------------------------- counting
@dataclass(frozen=True)
class RegionCount:
    spot: Spot
    count: int
    colonies: list[Colony]


def count_regions(
    colonies: Iterable[Colony],
    layout: GridLayout,
    center_px: tuple[float, float],
    um_per_px: float,
) -> list[RegionCount]:
    """Colonies per spot by centroid (build plan 8.4); a colony counts in one spot at most."""
    cols = list(colonies)
    out = []
    taken: set[int] = set()
    for spot in layout.spots():
        x, y, r = spot.to_px(center_px, um_per_px)
        inside = [c for c in cols if c.label not in taken and math.hypot(c.x - x, c.y - y) <= r]
        taken.update(c.label for c in inside)
        out.append(RegionCount(spot, len(inside), inside))
    return out

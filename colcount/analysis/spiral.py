"""Spiral plates (build plan 9.1).

A spiral plater deposits a known, decreasing volume along an Archimedean
spiral from the plate centre outwards. Counting a ring (or a sector of it)
and dividing by the volume deposited there gives CFU/ml without a dilution
series.

Angles are measured from the 0° mark on the stage (the +x direction of the
plate frame), counter-clockwise in plate coordinates, which is clockwise in
image coordinates because image y runs downwards.

The deposition table (radius in mm -> cumulative volume in µl from the plate
centre out to that radius) comes from the plater's manual; a CSV with columns
``radius_mm,volume_ul`` can be read with :func:`read_deposition_table`.
"""

from __future__ import annotations

import csv
import itertools
import math
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from colcount.analysis.measure import Colony
from colcount.calibration.geometry import PLATE_DIAMETER_MM, ZERO_MARK_MM

#: Volume deposited by an Eddy Jet-style 50 µl exponential spiral, as an example.
#: Replace with the table of the plater in use; this one is only a default.
EXAMPLE_TABLE_UL: tuple[tuple[float, float], ...] = (
    (8.0, 25.0), (12.0, 33.0), (16.0, 38.5), (20.0, 42.5), (24.0, 45.5),
    (28.0, 47.6), (32.0, 49.0), (36.0, 50.0),
)  # fmt: skip

MIN_COUNT_PER_SEGMENT = 20  # below this a segment is too noisy on its own
MAX_COUNT_PER_SEGMENT = 200  # above this colonies merge too much to count


class SpiralError(ValueError):
    pass


def read_deposition_table(path: Path) -> list[tuple[float, float]]:
    """``radius_mm,volume_ul`` rows (cumulative volume), sorted by radius."""
    rows: list[tuple[float, float]] = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            keys = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            try:
                rows.append((float(keys["radius_mm"]), float(keys["volume_ul"])))
            except (KeyError, ValueError) as exc:
                raise SpiralError(f"{path} line {n}: need radius_mm and volume_ul ({exc})") from exc
    if len(rows) < 2:
        raise SpiralError(f"{path}: at least two rows are needed")
    rows.sort()
    if any(b[1] < a[1] for a, b in itertools.pairwise(rows)):
        raise SpiralError(f"{path}: volume must not decrease with radius")
    return rows


@dataclass(frozen=True)
class SpiralLayout:
    """Rings (radii) x sectors (angles) over a spiral-plated dish."""

    name: str = "spiral"
    ring_edges_mm: Sequence[float] = (8.0, 16.0, 24.0, 32.0, 36.0)
    sectors: int = 4  # 1 = whole rings
    start_angle_deg: float = 0.0  # of the first sector, from the 0° mark
    table_ul: Sequence[tuple[float, float]] = EXAMPLE_TABLE_UL
    kind: str = "spiral"

    def __post_init__(self) -> None:
        if len(self.ring_edges_mm) < 2:
            raise SpiralError("a spiral layout needs at least two ring edges")
        if any(b <= a for a, b in zip(self.ring_edges_mm, self.ring_edges_mm[1:], strict=False)):
            raise SpiralError("ring edges must increase")
        if self.ring_edges_mm[-1] > PLATE_DIAMETER_MM / 2:
            raise SpiralError("the outer ring is outside the dish")
        if self.sectors < 1:
            raise SpiralError("at least one sector is needed")
        if len(self.table_ul) < 2:
            raise SpiralError("the deposition table needs at least two rows")

    # ---------------------------------------------------------- geometry
    def region_names(self) -> list[str]:
        out = []
        for i in range(len(self.ring_edges_mm) - 1):
            for s in range(self.sectors):
                out.append(f"R{i + 1}" if self.sectors == 1 else f"R{i + 1}S{s + 1}")
        return out

    def volume_ul(self, r_inner_mm: float, r_outer_mm: float) -> float:
        """Volume deposited between two radii, over one sector."""
        v = self._cumulative(r_outer_mm) - self._cumulative(r_inner_mm)
        if v <= 0:
            raise SpiralError(f"no volume between {r_inner_mm} and {r_outer_mm} mm")
        return v / self.sectors

    def _cumulative(self, r_mm: float) -> float:
        """Cumulative volume out to ``r_mm``, linearly interpolated, clamped at the ends."""
        rs = [r for r, _ in self.table_ul]
        vs = [v for _, v in self.table_ul]
        return float(np.interp(r_mm, rs, vs))

    def region(self, name: str) -> tuple[float, float, float, float]:
        """``(r_inner_mm, r_outer_mm, angle_from_deg, angle_to_deg)`` of a region."""
        names = self.region_names()
        if name not in names:
            raise SpiralError(f"no region {name}")
        idx = names.index(name)
        ring, sector = divmod(idx, self.sectors)
        width = 360.0 / self.sectors
        a0 = self.start_angle_deg + sector * width
        return (self.ring_edges_mm[ring], self.ring_edges_mm[ring + 1], a0, a0 + width)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["ring_edges_mm"] = list(self.ring_edges_mm)
        d["table_ul"] = [list(t) for t in self.table_ul]
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SpiralLayout:
        kw = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        # Keys that are absent keep the dataclass default, so a hand-written or
        # older layouts.json still loads.
        if "ring_edges_mm" in kw:
            kw["ring_edges_mm"] = tuple(float(r) for r in kw["ring_edges_mm"])
        if "table_ul" in kw:
            kw["table_ul"] = tuple((float(r), float(v)) for r, v in kw["table_ul"])
        return cls(**kw)


# ----------------------------------------------------------- 0° mark
def find_zero_angle(
    image: NDArray[np.generic],
    center_px: tuple[float, float],
    um_per_px: float,
    search_mm: tuple[float, float] = (ZERO_MARK_MM[0] - 1.0, ZERO_MARK_MM[1] + 1.0),
) -> float:
    """Angle (degrees, image frame) of the 0° mark on the stage around the pocket.

    The mark is a short radial bar outside the dish, painted in the same ink as
    the fiducials: dark in backlight, bright in darkfield and top light. The
    search ring is averaged per degree and the strongest deviation from the
    ring's median is taken, refined by a weighted mean over its neighbours.
    """
    a = np.asarray(image, dtype=np.float32)
    rows, cols = a.shape[:2]
    yy, xx = np.ogrid[:rows, :cols]
    dx, dy = xx - center_px[0], yy - center_px[1]
    r = np.hypot(dx, dy) * um_per_px / 1000.0
    band = (r >= search_mm[0]) & (r <= search_mm[1])
    if not band.any():
        raise SpiralError("the 0° mark search ring falls outside the image")
    angle = (np.degrees(np.arctan2(dy, dx)) + 360.0) % 360.0
    values = a
    bins = np.arange(0.0, 360.5, 1.0)
    idx = np.clip(np.digitize(angle[band], bins) - 1, 0, 359)
    sums = np.bincount(idx, weights=values[band].astype(np.float64), minlength=360)
    counts = np.bincount(idx, minlength=360).astype(np.float64)
    profile = sums / np.maximum(counts, 1)
    # Near the top and bottom of the frame the search ring runs off the sensor;
    # those angles see only the bright pocket, so leave them out.
    full = counts >= 0.9 * counts.max()
    if not full.any():
        raise SpiralError("the 0° mark search ring falls outside the image")
    profile = ndimage.uniform_filter1d(profile, 3, mode="wrap")
    median = float(np.median(profile[full]))
    contrast = np.where(full, np.abs(profile - median), -np.inf)
    peak = int(np.argmax(contrast))
    if not np.isfinite(contrast[peak]) or contrast[peak] < 0.02 * max(median, 1.0):
        raise SpiralError("no 0° mark found around the dish")
    contrast = np.where(full, np.abs(profile - median), 0.0)
    # Weighted mean over +-5 degrees for sub-degree accuracy.
    offs = np.arange(-5, 6)
    window = contrast[(peak + offs) % 360]
    if window.sum() <= 0:
        return float(peak)
    return float((peak + (offs * window).sum() / window.sum()) % 360.0)


# --------------------------------------------------------------- counting
@dataclass(frozen=True)
class SpiralCount:
    name: str
    count: int
    r_inner_mm: float
    r_outer_mm: float
    angle_from_deg: float
    angle_to_deg: float
    volume_ul: float
    colonies: list[Colony] = field(default_factory=list)

    @property
    def per_ml(self) -> float:
        return self.count * 1000.0 / self.volume_ul


def count_spiral(
    colonies: Iterable[Colony],
    layout: SpiralLayout,
    center_px: tuple[float, float],
    um_per_px: float,
    zero_angle_deg: float = 0.0,
) -> list[SpiralCount]:
    """Colonies per ring sector (build plan 9.1), with the volume deposited there."""
    out: list[SpiralCount] = []
    cols = list(colonies)
    polar = []
    for c in cols:
        dx, dy = c.x - center_px[0], c.y - center_px[1]
        r_mm = math.hypot(dx, dy) * um_per_px / 1000.0
        a = (math.degrees(math.atan2(dy, dx)) - zero_angle_deg) % 360.0
        polar.append((r_mm, a))
    for name in layout.region_names():
        r0, r1, a0, a1 = layout.region(name)
        inside = [
            c
            for c, (r_mm, a) in zip(cols, polar, strict=True)
            if r0 <= r_mm < r1 and ((a - a0) % 360.0) < (a1 - a0)
        ]
        out.append(SpiralCount(name, len(inside), r0, r1, a0, a1, layout.volume_ul(r0, r1), inside))
    return out


def countable(
    counts: Sequence[SpiralCount],
    min_count: int = MIN_COUNT_PER_SEGMENT,
    max_count: int = MAX_COUNT_PER_SEGMENT,
) -> list[SpiralCount]:
    """The segments dense enough to be reliable but not too crowded."""
    return [c for c in counts if min_count <= c.count <= max_count]


def titre_per_ml(
    counts: Sequence[SpiralCount],
    min_count: int = MIN_COUNT_PER_SEGMENT,
    max_count: int = MAX_COUNT_PER_SEGMENT,
) -> float | None:
    """CFU/ml from the countable segments: total colonies over total volume.

    The rule of the spiral method: use the outermost region where colonies are
    still countable, which here means every segment in the countable band.
    Returns ``None`` when no segment qualifies.
    """
    good = countable(counts, min_count, max_count)
    if not good:
        return None
    n = sum(c.count for c in good)
    v = sum(c.volume_ul for c in good)
    return n * 1000.0 / v

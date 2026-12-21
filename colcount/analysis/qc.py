"""QC flags (build plan 4.6).

``no_plate``, ``focus`` and ``exposure`` make an image unusable: the run
stops and the operator retakes or skips. ``tntc``, ``merged`` and ``drift``
are reported with the count.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from colcount.analysis.params import AnalysisParams

Flag = Literal[
    "tntc", "merged", "focus", "exposure", "no_plate", "drift", "analysis_error", "no_lawn",
    "confluent_lysis",
]  # fmt: skip
FLAG_ORDER: tuple[Flag, ...] = (
    "no_plate",
    "exposure",
    "focus",
    "drift",
    "tntc",
    "merged",
    "no_lawn",
    "confluent_lysis",
    "analysis_error",
)
UNUSABLE: frozenset[str] = frozenset({"no_plate", "exposure", "focus", "analysis_error"})


@dataclass(frozen=True)
class QcInputs:
    count: int
    coverage: float  # colony area / counting area
    merged_fraction: float
    saturated_fraction: float  # pixels at full scale inside the plate
    median_level: float  # median raw level inside the plate, fraction of full scale
    focus_ratio: float | None  # focus / calibrated focus, None if unknown
    drift_warnings: Sequence[str] = ()
    plate_found: bool = True


def exposure_stats(
    img: NDArray[np.generic], mask: NDArray[np.bool_], full_scale: int
) -> tuple[float, float]:
    vals = np.asarray(img)[mask]
    if vals.size == 0:
        return 0.0, 0.0
    saturated = float(np.count_nonzero(vals >= full_scale)) / vals.size
    return saturated, float(np.median(vals)) / full_scale


def qc_flags(q: QcInputs, params: AnalysisParams | None = None) -> list[Flag]:
    params = params or AnalysisParams()
    flags: set[Flag] = set()
    if not q.plate_found:
        flags.add("no_plate")
    if q.saturated_fraction > params.saturated_fraction or (
        q.plate_found and q.median_level < params.dark_level
    ):
        flags.add("exposure")
    if q.focus_ratio is not None and q.focus_ratio < params.focus_fraction:
        flags.add("focus")
    if q.drift_warnings:
        flags.add("drift")
    if q.count > params.tntc_count or q.coverage > params.tntc_coverage:
        flags.add("tntc")
    if q.merged_fraction > params.merged_fraction:
        flags.add("merged")
    return [f for f in FLAG_ORDER if f in flags]


def is_unusable(flags: Sequence[str]) -> bool:
    return any(f in UNUSABLE for f in flags)


#: Agar inside the dish vs the open backlight ring around it. Clear agar is about
#: as bright as the ring; a bacterial lawn absorbs a good part of the light.
LAWN_RATIO = 0.85


def lawn_check(
    img: NDArray[np.generic],
    plate_mask: NDArray[np.bool_],
    center: tuple[float, float],
    radius_px: float,
    um_per_px: float,
    mode: str,
    count_type: str,
    coverage: float,
    tntc_coverage: float = 0.5,
) -> dict[str, float | bool]:
    """PFU checks (build plan 8.5): is there a lawn, and is it lysed all over?

    Only for PFU plates in backlight. ``no_lawn``: the agar is as bright as the
    pocket ring around the dish, so there is no lawn to see plaques in.
    ``confluent_lysis``: plaques cover most of the plate.
    """
    if count_type.upper() != "PFU" or mode.split()[0].upper() != "BL":
        return {}
    a = np.asarray(img, dtype=np.float32)
    rows, cols = a.shape[:2]
    yy, xx = np.ogrid[:rows, :cols]
    d = np.hypot(xx - center[0], yy - center[1])
    k = 1000.0 / um_per_px
    ring = (d > radius_px + 0.5 * k) & (d < radius_px + 2.5 * k)
    if not ring.any() or not plate_mask.any():
        return {}
    ring_level = float(np.percentile(a[ring], 90))
    agar_level = float(np.median(a[plate_mask]))
    ratio = agar_level / max(ring_level, 1e-6)
    return {
        "lawn_ratio": round(ratio, 3),
        "no_lawn": ratio > LAWN_RATIO,
        "confluent_lysis": coverage > tntc_coverage,
    }

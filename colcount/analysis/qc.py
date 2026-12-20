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

Flag = Literal["tntc", "merged", "focus", "exposure", "no_plate", "drift", "analysis_error"]
FLAG_ORDER: tuple[Flag, ...] = (
    "no_plate",
    "exposure",
    "focus",
    "drift",
    "tntc",
    "merged",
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

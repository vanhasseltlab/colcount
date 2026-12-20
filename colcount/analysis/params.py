"""Analysis parameters and their hash (build plan 4.7: reproducible results)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Literal

ALGORITHM_VERSION = "classical-1.0"

Polarity = Literal["dark", "bright"]


@dataclass(frozen=True)
class AnalysisParams:
    # plate mask (4.1)
    rim_band_mm: float = 3.0
    rim_search_mm: float = 3.0  # search for the rim this far inside/outside the nominal radius
    # preprocessing (4.2)
    background_kernel_mm: float = 4.0  # larger than the largest colony
    background_downsample: int = 8
    # segmentation (4.3)
    threshold_sigma: float = 6.0  # threshold = max(k x noise, min_contrast)
    min_contrast: float = 0.08  # relative to the background
    min_colony_diameter_mm: float = 0.3
    # splitting (4.4)
    split_h_fraction: float = 0.15  # h-maxima depth as a fraction of the typical radius
    split_min_h_px: float = 1.5
    split_area_factor: float = 1.5  # blobs larger than this x typical area are split candidates
    split_solidity: float = 0.97  # or less solid than this
    single_solidity: float = 0.95  # blobs at least this solid define the typical colony
    merged_solidity: float = 0.9  # unsplit blobs below this count as merged
    split_intensity_h: float = 0.02  # dome depth (relative contrast) for intensity seeds
    split_intensity_sigma_px: float = 1.5
    # QC (4.6)
    tntc_count: int = 1000
    tntc_coverage: float = 0.5
    merged_fraction: float = 0.2
    saturated_fraction: float = 0.01
    dark_level: float = 0.04  # median agar below this fraction of full scale -> exposure flag
    focus_fraction: float = 0.7
    full_scale: int = 4095

    def to_dict(self) -> dict[str, float | int | str]:
        return asdict(self)

    def hash(self) -> str:
        """Stable short hash of the parameter set and algorithm version."""
        payload = json.dumps({"v": ALGORITHM_VERSION, **self.to_dict()}, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

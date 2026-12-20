"""Per-colony measurements (build plan 4.5)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from skimage.measure import regionprops


@dataclass(frozen=True)
class Colony:
    label: int
    x: float  # centroid, image pixels
    y: float
    area_px: float
    diameter_px: float  # equivalent circle diameter
    diameter_mm: float
    circularity: float  # 4 pi A / P^2, 1 for a disc
    mean_signal: float  # mean normalised contrast

    def to_dict(self) -> dict[str, Any]:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in asdict(self).items()}


def measure_colonies(
    labels: NDArray[np.int32], signal: NDArray[np.float32], um_per_px: float
) -> list[Colony]:
    out: list[Colony] = []
    for p in regionprops(labels, intensity_image=signal):
        d = math.sqrt(4 * p.area / math.pi)
        perim = p.perimeter or 1.0
        out.append(
            Colony(
                label=int(p.label),
                x=float(p.centroid[1]),
                y=float(p.centroid[0]),
                area_px=float(p.area),
                diameter_px=d,
                diameter_mm=d * um_per_px / 1000,
                circularity=float(min(1.0, 4 * math.pi * p.area / perim**2)),
                mean_signal=float(p.intensity_mean),
            )
        )
    return out

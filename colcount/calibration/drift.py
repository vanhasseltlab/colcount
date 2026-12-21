"""Per-image drift check (build plan 3.6, architecture §3.3).

Every plate image shows the fiducials and scale bar, so each capture is
checked against the active calibration: scale within ±1 %, fiducials within
±5 px, focus at least 70 % of the calibrated score.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from colcount.calibration.fiducials import CalibrationError, find_fiducials
from colcount.calibration.focus import focus_score, scale_bar_roi
from colcount.calibration.record import CalibrationRecord
from colcount.calibration.scale import measure_scale_bar

WarningKind = Literal["fiducials_missing", "fiducials_moved", "scale", "focus"]


@dataclass(frozen=True)
class DriftWarning:
    kind: WarningKind
    message: str

    def __str__(self) -> str:
        return f"{self.kind}: {self.message}"


@dataclass(frozen=True)
class ImageGeometry:
    """What one image says about the optics."""

    fiducials_px: NDArray[np.float64]
    um_per_px: float
    focus: float


@dataclass(frozen=True)
class DriftLimits:
    scale_fraction: float = 0.01
    fiducial_px: float = 5.0
    focus_fraction: float = 0.7


def measure_image(
    img: NDArray[np.generic], calibration: CalibrationRecord | None = None
) -> ImageGeometry:
    """Fiducials, scale and focus of one image (raises CalibrationError if marks are missing)."""
    expected = np.asarray(calibration.fiducials_px) if calibration else None
    um = calibration.um_per_px if calibration else 33.0
    fid = find_fiducials(img, um, expected)
    scale = measure_scale_bar(img, fid)
    focus = focus_score(img, scale_bar_roi(fid, img.shape))
    return ImageGeometry(fid, scale.um_per_px, focus)


def drift_check(
    img: NDArray[np.generic],
    calibration: CalibrationRecord,
    limits: DriftLimits | None = None,
) -> list[DriftWarning]:
    """Warnings for this image relative to the calibration; empty when all is well."""
    limits = limits or DriftLimits()
    try:
        geo = measure_image(img, calibration)
    except CalibrationError as exc:
        return [DriftWarning("fiducials_missing", str(exc))]
    return compare(geo, calibration, limits)


def compare(
    geo: ImageGeometry, calibration: CalibrationRecord, limits: DriftLimits | None = None
) -> list[DriftWarning]:
    limits = limits or DriftLimits()
    warnings: list[DriftWarning] = []
    moved = np.linalg.norm(geo.fiducials_px - np.asarray(calibration.fiducials_px), axis=1)
    if moved.max() > limits.fiducial_px:
        warnings.append(
            DriftWarning(
                "fiducials_moved",
                f"fiducials moved up to {moved.max():.1f} px (limit {limits.fiducial_px:g})",
            )
        )
    rel = geo.um_per_px / calibration.um_per_px - 1
    if abs(rel) > limits.scale_fraction:
        warnings.append(
            DriftWarning("scale", f"scale {geo.um_per_px:.2f} µm/px is {rel:+.1%} from calibration")
        )
    if (
        calibration.comparable_focus
        and geo.focus < limits.focus_fraction * calibration.comparable_focus
    ):
        warnings.append(
            DriftWarning(
                "focus",
                f"focus {geo.focus / (calibration.comparable_focus or 1.0):.0%}"
                " of the calibrated score",
            )
        )
    return warnings

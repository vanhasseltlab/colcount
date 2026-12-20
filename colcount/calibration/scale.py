"""Scale bar measurement -> µm/px (build plan 3.2).

The 30 mm bar's position is predicted from the fiducials (affine fit from the
reference geometry). The intensity profile along the bar's axis, averaged
over the central part of its width, is cut at half contrast at both ends,
with linear interpolation, giving the length in pixels to a fraction of a
pixel.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from colcount.calibration.fiducials import CalibrationError, apply_affine, fit_affine
from colcount.calibration.geometry import (
    FIDUCIALS_MM,
    SCALE_BAR_LENGTH_MM,
    SCALE_BAR_MM,
    SCALE_BAR_WIDTH_MM,
)


@dataclass(frozen=True)
class ScaleMeasurement:
    um_per_px: float
    length_px: float
    ends_px: NDArray[np.float64]  # (2, 2) measured end points (x, y)


def _crossing(profile: NDArray[np.float64], level: float, start: int, step: int) -> float:
    """Index (fractional) where ``profile`` first crosses ``level`` walking from ``start``."""
    i = start
    n = len(profile)
    while 0 <= i + step < n:
        a, b = profile[i], profile[i + step]
        if (a - level) * (b - level) <= 0 and a != b:
            return float(i + step * (a - level) / (a - b))
        i += step
    raise CalibrationError("scale bar end not found")


def measure_scale_bar(
    img: NDArray[np.generic],
    fiducials_px: NDArray[np.float64],
    sample_step_px: float = 0.5,
) -> ScaleMeasurement:
    """Length of the scale bar and the resulting µm/px."""
    to_px = fit_affine(np.array(FIDUCIALS_MM), fiducials_px)
    px_per_mm = float(np.sqrt(abs(np.linalg.det(to_px[:, :2]))))
    p0, p1 = apply_affine(to_px, np.array(SCALE_BAR_MM))
    axis = (p1 - p0) / np.linalg.norm(p1 - p0)
    normal = np.array([-axis[1], axis[0]])

    margin = 3.0 * px_per_mm
    total = float(np.linalg.norm(p1 - p0)) + 2 * margin
    t = np.arange(0.0, total, sample_step_px) - margin
    half_band = 0.3 * SCALE_BAR_WIDTH_MM * px_per_mm
    offsets = np.linspace(-half_band, half_band, 9)
    xs = p0[0] + t[None, :] * axis[0] + offsets[:, None] * normal[0]
    ys = p0[1] + t[None, :] * axis[1] + offsets[:, None] * normal[1]
    samples = ndimage.map_coordinates(
        np.asarray(img, dtype=np.float32), [ys.ravel(), xs.ravel()], order=1, mode="nearest"
    ).reshape(xs.shape)
    profile = samples.mean(axis=0).astype(np.float64)

    outside = (t < -0.5 * margin) | (t > t[-1] - 0.5 * margin)
    inside = (t > 0.2 * (t[-1] - margin)) & (t < 0.8 * (t[-1] - margin))
    bg = float(np.median(profile[outside]))
    bar = float(np.median(profile[inside]))
    if abs(bar - bg) < 0.1 * max(abs(bg), 1.0):
        raise CalibrationError("scale bar not found: no contrast along its expected position")
    level = (bg + bar) / 2
    mid = int(np.argmin(np.abs(t - (t[-1] - margin) / 2)))
    i0 = _crossing(profile, level, mid, -1)
    i1 = _crossing(profile, level, mid, +1)
    length = (i1 - i0) * sample_step_px
    ends = np.array(
        [p0 + (i0 * sample_step_px - margin) * axis, p0 + (i1 * sample_step_px - margin) * axis]
    )
    return ScaleMeasurement(SCALE_BAR_LENGTH_MM * 1000.0 / length, float(length), ends)

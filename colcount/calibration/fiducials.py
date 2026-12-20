"""Fiducial dot detection (build plan 3.1).

The three dots sit on the stage around the pocket at known positions
(:mod:`colcount.calibration.geometry`). Each is searched in a window around
its expected position, so colonies on the plate never compete. Inside the
window the dot is the blob whose size and roundness fit a 2 mm dot best and
that lies closest to the expected position; its centre is the contrast-
weighted centroid over the blob, which is sub-pixel accurate on anti-aliased
edges.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from colcount.calibration.geometry import (
    FIDUCIAL_DIAMETER_MM,
    FIDUCIALS_MM,
    NOMINAL_UM_PER_PX,
    nominal_px,
)


class CalibrationError(RuntimeError):
    """A calibration mark was not found."""


@dataclass(frozen=True)
class Blob:
    center: tuple[float, float]  # x, y in image pixels
    area_px: float
    roundness: float  # 1 = perfect disc
    contrast: float  # mean |signal - background| / background


def _window(center: NDArray[np.float64], half: int, shape: tuple[int, ...]) -> tuple[slice, slice]:
    x, y = center
    r0, r1 = max(int(y) - half, 0), min(int(y) + half + 1, shape[0])
    c0, c1 = max(int(x) - half, 0), min(int(x) + half + 1, shape[1])
    if r1 <= r0 or c1 <= c0:
        raise CalibrationError(f"search window around {center} is outside the image")
    return slice(r0, r1), slice(c0, c1)


def find_dot(
    img: NDArray[np.generic],
    expected: NDArray[np.float64],
    diameter_px: float,
    search_px: int,
) -> Blob:
    """Find the dot closest to ``expected`` (x, y) whose size matches ``diameter_px``."""
    sl = _window(expected, search_px, img.shape)
    win = img[sl].astype(np.float32)
    bg = float(np.median(win))
    spread = float(np.median(np.abs(win - bg))) * 1.4826 + 1e-6
    dark = bg - win
    bright = win - bg
    # Polarity: marks are dark on the stage in backlight, can be bright in darkfield.
    signal = dark if dark.max() >= bright.max() else bright
    peak = float(signal.max())
    if peak < 6 * spread:
        raise CalibrationError(f"no dot near {expected.round(1).tolist()}: no contrast")
    mask = signal > 0.5 * peak
    labels, n = ndimage.label(mask)
    if n == 0:
        raise CalibrationError(f"no dot near {expected.round(1).tolist()}")
    expected_area = math.pi * (diameter_px / 2) ** 2
    idx = np.arange(1, n + 1)
    areas = ndimage.sum_labels(np.ones_like(signal), labels, idx)
    best: tuple[float, Blob] | None = None
    for lab, area in zip(idx, areas, strict=True):
        if not 0.4 * expected_area <= area <= 2.0 * expected_area:
            continue
        rows, cols = np.nonzero(labels == lab)
        h = rows.max() - rows.min() + 1
        w = cols.max() - cols.min() + 1
        roundness = min(h, w) / max(h, w) * min(1.0, area / (math.pi / 4 * h * w))
        if roundness < 0.7:
            continue
        # Sub-pixel centre: contrast-weighted centroid over the blob grown by 2 px,
        # so the anti-aliased edge pixels count with their partial weight.
        region = ndimage.binary_dilation(labels == lab, iterations=2)
        weights = np.where(region, np.clip(signal, 0, None), 0)
        cy, cx = ndimage.center_of_mass(weights)
        center = (cx + sl[1].start, cy + sl[0].start)
        dist = math.dist(center, expected)
        size_err = abs(area / expected_area - 1)
        score = dist / diameter_px + 2 * size_err + 2 * (1 - roundness)
        blob = Blob(
            center,
            float(area),
            float(roundness),
            float(signal[labels == lab].mean() / max(bg, 1e-6)),
        )
        if best is None or score < best[0]:
            best = (score, blob)
    if best is None:
        raise CalibrationError(f"no dot of the right size near {expected.round(1).tolist()}")
    return best[1]


def find_fiducials(
    img: NDArray[np.generic],
    um_per_px: float = NOMINAL_UM_PER_PX,
    expected_px: NDArray[np.float64] | None = None,
    search_mm: float = 6.0,
) -> NDArray[np.float64]:
    """Sub-pixel centres (3 x 2, x/y) of the three fiducial dots, in geometry order.

    ``expected_px`` defaults to the nominal positions; pass the calibrated
    positions to follow a camera that has moved a little.
    """
    if expected_px is None:
        expected_px = nominal_px(FIDUCIALS_MM, um_per_px, img.shape[:2])
    diameter_px = FIDUCIAL_DIAMETER_MM * 1000 / um_per_px
    search_px = int(search_mm * 1000 / um_per_px)
    return np.array([find_dot(img, e, diameter_px, search_px).center for e in expected_px])


def fit_affine(src: NDArray[np.float64], dst: NDArray[np.float64]) -> NDArray[np.float64]:
    """Least-squares 2x3 affine mapping ``src`` points onto ``dst`` (exact for 3 points)."""
    src = np.asarray(src, float)
    dst = np.asarray(dst, float)
    if len(src) < 3:
        raise ValueError("an affine fit needs at least 3 points")
    a = np.hstack([src, np.ones((len(src), 1))])
    sol, *_ = np.linalg.lstsq(a, dst, rcond=None)
    out: NDArray[np.float64] = sol.T
    return out


def apply_affine(m: NDArray[np.float64], pts: NDArray[np.float64]) -> NDArray[np.float64]:
    pts = np.atleast_2d(np.asarray(pts, float))
    out: NDArray[np.float64] = pts @ m[:, :2].T + m[:, 2]
    return out

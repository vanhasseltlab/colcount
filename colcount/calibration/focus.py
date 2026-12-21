"""Focus score (build plan 3.3): variance of the Laplacian over the squared mean level.

Higher is sharper. Computed on a region with fixed sharp edges (the scale bar
and its surroundings by default), so the score does not depend on what is on
the plate.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from colcount.calibration.fiducials import apply_affine, fit_affine
from colcount.calibration.geometry import FIDUCIALS_MM, SCALE_BAR_MM

Roi = tuple[slice, slice]

#: Bumped whenever :func:`focus_score` changes, so a stored ``focus_reference``
#: from an older version is not compared with a score from this one.
#: 1: raw Laplacian variance. 2: divided by the squared mean level.
FOCUS_SCORE_VERSION = 2


def focus_score(img: NDArray[np.generic], roi: Roi | None = None) -> float:
    region = np.asarray(img if roi is None else img[roi], dtype=np.float32)
    if region.size < 9:
        raise ValueError("focus ROI is too small")
    lap = ndimage.laplace(region)
    # Divided by the squared mean level, so exposure and gain do not change the score.
    mean = float(region.mean())
    return float(lap.var()) / max(mean * mean, 1e-6) * 1e4


def scale_bar_roi(
    fiducials_px: NDArray[np.float64], shape: tuple[int, ...], pad_mm: float = 2.0
) -> Roi:
    """ROI around the scale bar, predicted from the fiducials."""
    to_px = fit_affine(np.array(FIDUCIALS_MM), fiducials_px)
    (x0, y0), (x1, y1) = SCALE_BAR_MM
    corners = apply_affine(
        to_px,
        np.array([[x0 - pad_mm, y0 - pad_mm], [x1 + pad_mm, y0 - pad_mm],
                  [x0 - pad_mm, y1 + pad_mm], [x1 + pad_mm, y1 + pad_mm]]),
    )  # fmt: skip
    c0 = max(int(corners[:, 0].min()), 0)
    c1 = min(int(np.ceil(corners[:, 0].max())) + 1, shape[1])
    r0 = max(int(corners[:, 1].min()), 0)
    r1 = min(int(np.ceil(corners[:, 1].max())) + 1, shape[0])
    return slice(r0, r1), slice(c0, c1)

"""Reference geometry of the rev C stage (docs/hardware_revC.md §2 and §10).

Positions in millimetres in a stage frame centred on the pocket, x to the
right and y down as in the image. The synthetic generator draws these marks
and the calibration functions look for them.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

IMAGE_SHAPE = (3036, 4024)  # rows, cols
NOMINAL_UM_PER_PX = 33.0

PLATE_DIAMETER_MM = 90.0
POCKET_DIAMETER_MM = 95.5
RIM_WIDTH_MM = 1.0
FIDUCIAL_DIAMETER_MM = 2.0
#: Fiducial dot centres. An L shape, so the orientation is unambiguous.
FIDUCIALS_MM: tuple[tuple[float, float], ...] = ((-58.0, -40.0), (58.0, -40.0), (-58.0, 40.0))
SCALE_BAR_LENGTH_MM = 30.0
SCALE_BAR_WIDTH_MM = 1.0
#: Scale bar centre line end points: vertical, right of the pocket.
SCALE_BAR_MM: tuple[tuple[float, float], tuple[float, float]] = ((60.0, -5.0), (60.0, 25.0))
#: 0° mark: small radial bar just outside the pocket at 3 o'clock (x0, x1, y0, y1).
ZERO_MARK_MM: tuple[float, float, float, float] = (49.0, 52.0, -0.75, 0.75)


def image_center(shape: tuple[int, int] = IMAGE_SHAPE) -> NDArray[np.float64]:
    rows, cols = shape
    return np.array([(cols - 1) / 2.0, (rows - 1) / 2.0])


def nominal_px(
    points_mm: NDArray[np.float64] | tuple[tuple[float, float], ...],
    um_per_px: float = NOMINAL_UM_PER_PX,
    shape: tuple[int, int] = IMAGE_SHAPE,
) -> NDArray[np.float64]:
    """Where stage points land in a level, centred camera at the nominal scale."""
    pts = np.atleast_2d(np.asarray(points_mm, dtype=float))
    out: NDArray[np.float64] = pts * (1000.0 / um_per_px) + image_center(shape)
    return out

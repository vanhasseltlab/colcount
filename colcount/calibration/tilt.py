"""Tilt from the fiducials (build plan 3.4) and levelling indicators.

The three fiducials found in the image are compared with their reference
positions (recorded when the camera was level, or the nominal geometry) by an
affine fit. A camera tilted by θ about the y axis foreshortens distances along
x by cos θ (and likewise for x/y swapped), so after removing rotation (polar
decomposition), the remaining stretch along x and y gives the tilt about
each axis.

Two ways to treat the overall scale:

- ``absolute=True`` (default): the reference was recorded at the same camera
  height, so any shrink along an axis is tilt. This recovers tilt about both
  axes at once. Rev C has fixed optics (locked focus, fixed camera height), so
  this is the normal case.
- ``absolute=False``: divide out the larger principal scale first, so a change
  of camera height is not read as tilt; only the difference between the two
  axes is reported (tilt about both axes by the same angle is invisible).

Limits: an affine fit gives the size of each tilt but not its sign (which side
is low); the sign needs the perspective cue of four or more points, which the
P-11 calibration target in the calibration screen (3.8) provides.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from colcount.calibration.fiducials import fit_affine


@dataclass(frozen=True)
class Tilt:
    tilt_x_deg: float  # about the y axis: foreshortening along x
    tilt_y_deg: float  # about the x axis: foreshortening along y
    rotation_deg: float  # in-plane rotation of the camera
    scale: float  # overall magnification relative to the reference (height change)
    shift_px: tuple[float, float]


Status = Literal["ok", "adjust"]


@dataclass(frozen=True)
class LevellingIndicators:
    """The three indicators of the guided-levelling view: green when within tolerance."""

    tilt_x: Status
    tilt_y: Status
    rotation: Status

    @property
    def all_ok(self) -> bool:
        return self.tilt_x == self.tilt_y == self.rotation == "ok"


def tilt_from_fiducials(
    points_px: NDArray[np.float64], reference_px: NDArray[np.float64], absolute: bool = True
) -> Tilt:
    m = fit_affine(np.asarray(reference_px, float), np.asarray(points_px, float))
    a = m[:, :2]
    u, s, vt = np.linalg.svd(a)
    r = u @ vt
    if np.linalg.det(r) < 0:
        raise ValueError("fiducials are mirrored relative to the reference")
    stretch = vt.T @ np.diag(s) @ vt  # symmetric part: A = R @ stretch
    scale = float(np.sqrt(s[0] * s[1]))
    norm = 1.0 if absolute else float(s.max())
    sx = min(1.0, float(stretch[0, 0]) / norm)
    sy = min(1.0, float(stretch[1, 1]) / norm)
    return Tilt(
        tilt_x_deg=math.degrees(math.acos(sx)),
        tilt_y_deg=math.degrees(math.acos(sy)),
        rotation_deg=math.degrees(math.atan2(r[1, 0], r[0, 0])),
        scale=scale,
        shift_px=(float(m[0, 2]), float(m[1, 2])),
    )


def levelling_indicators(
    tilt: Tilt, tilt_tolerance_deg: float = 0.25, rotation_tolerance_deg: float = 0.5
) -> LevellingIndicators:
    def status(value: float, tol: float) -> Status:
        return "ok" if abs(value) <= tol else "adjust"

    return LevellingIndicators(
        status(tilt.tilt_x_deg, tilt_tolerance_deg),
        status(tilt.tilt_y_deg, tilt_tolerance_deg),
        status(tilt.rotation_deg, rotation_tolerance_deg),
    )

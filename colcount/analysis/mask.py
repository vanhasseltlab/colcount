"""Plate mask (build plan 4.1): rim circle fit from the pocket geometry.

The dish lies in a fixed pocket, so its rim is searched along rays from the
expected centre within a few millimetres of the nominal radius. On each ray
the rim is where the profile departs most from the agar/pocket level (a dark
ring in backlight, a bright one in darkfield). A circle fitted to these
points, with outlier rejection, gives centre and radius; the mask excludes a
band inside the rim.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from colcount.analysis.params import AnalysisParams
from colcount.calibration.geometry import PLATE_DIAMETER_MM, RIM_WIDTH_MM, image_center


class NoPlateError(RuntimeError):
    """No dish rim was found."""


@dataclass(frozen=True)
class PlateMask:
    center: tuple[float, float]  # x, y
    radius_px: float  # outer edge of the dish wall
    inner_radius_px: float  # counting region radius (rim band excluded)
    rim_points: int  # rays that found the rim

    def mask(self, shape: tuple[int, ...]) -> NDArray[np.bool_]:
        rows, cols = shape[:2]
        yy, xx = np.ogrid[:rows, :cols]
        cx, cy = self.center
        return bool_array((xx - cx) ** 2 + (yy - cy) ** 2 <= self.inner_radius_px**2)

    def bbox(self, shape: tuple[int, ...]) -> tuple[slice, slice]:
        cx, cy = self.center
        r = self.inner_radius_px
        return (
            slice(max(int(cy - r) - 1, 0), min(int(cy + r) + 2, shape[0])),
            slice(max(int(cx - r) - 1, 0), min(int(cx + r) + 2, shape[1])),
        )


def bool_array(a: object) -> NDArray[np.bool_]:
    return np.asarray(a, dtype=bool)


def fit_circle(x: NDArray[np.float64], y: NDArray[np.float64]) -> tuple[float, float, float]:
    """Algebraic least-squares circle (Kåsa): returns cx, cy, r."""
    a = np.column_stack([x, y, np.ones_like(x)])
    b = x**2 + y**2
    sol, *_ = np.linalg.lstsq(a, b, rcond=None)
    cx, cy = sol[0] / 2, sol[1] / 2
    r = math.sqrt(sol[2] + cx**2 + cy**2)
    return float(cx), float(cy), r


def find_plate(
    img: NDArray[np.generic],
    um_per_px: float,
    params: AnalysisParams | None = None,
    expected_center: tuple[float, float] | None = None,
    n_rays: int = 180,
    rim: Literal["dark", "bright"] = "dark",
) -> PlateMask:
    """Find the dish. ``rim`` is how the wall looks against the agar: dark in backlight."""
    params = params or AnalysisParams()
    px_per_mm = 1000.0 / um_per_px
    cx0, cy0 = expected_center or tuple(image_center(img.shape[:2]))
    r_nominal = (PLATE_DIAMETER_MM - RIM_WIDTH_MM) / 2 * px_per_mm  # middle of the wall
    search = params.rim_search_mm * px_per_mm
    ring = 1.5 * px_per_mm  # compare each radius with the mean at +-1.5 mm
    step = 0.5
    radii = np.arange(r_nominal - search - ring, r_nominal + search + ring, step)
    angles = np.linspace(0, 2 * np.pi, n_rays, endpoint=False)
    # Average three parallel lines per ray to suppress noise.
    offsets = np.array([-1.0, 0.0, 1.0])
    ca, sa = np.cos(angles), np.sin(angles)
    xs = cx0 + radii[None, None, :] * ca[:, None, None] - offsets[None, :, None] * sa[:, None, None]
    ys = cy0 + radii[None, None, :] * sa[:, None, None] + offsets[None, :, None] * ca[:, None, None]
    prof = (
        ndimage.map_coordinates(
            np.asarray(img, dtype=np.float32), [ys.ravel(), xs.ravel()], order=1, mode="nearest"
        )
        .reshape(xs.shape)
        .mean(axis=1)
    )
    prof = ndimage.gaussian_filter1d(prof, 1.5, axis=1)

    # Ring detector: a thin wall stands out against both neighbours, a step edge
    # (the pocket border) only against one, so it responds half as strongly.
    k = round(ring / step)
    dev = prof[:, k:-k] - (prof[:, : -2 * k] + prof[:, 2 * k :]) / 2
    radii = radii[k:-k]
    if rim == "dark":
        dev = -dev
    idx = dev.argmax(axis=1)
    strength = dev[np.arange(n_rays), idx]
    noise = float(np.median(np.abs(np.diff(prof, axis=1)))) * 3 + 1e-6
    ok = strength > 8 * noise
    if ok.sum() < n_rays * 0.5:
        raise NoPlateError(f"dish rim found on only {int(ok.sum())} of {n_rays} rays")

    # The wall is ~1 mm wide, so the response has a plateau: take the weighted
    # centre of the part above half the peak, around the peak.
    r_found = np.empty(n_rays)
    for i in range(n_rays):
        half = 0.5 * strength[i]
        lo = hi = int(idx[i])
        while lo > 0 and dev[i, lo - 1] > half:
            lo -= 1
        while hi < dev.shape[1] - 1 and dev[i, hi + 1] > half:
            hi += 1
        w = dev[i, lo : hi + 1] - half
        r_found[i] = (
            float((radii[lo : hi + 1] * w).sum() / w.sum()) if w.sum() > 0 else radii[idx[i]]
        )
    x = cx0 + r_found * ca
    y = cy0 + r_found * sa
    keep = ok.copy()
    for _ in range(3):
        cx, cy, r = fit_circle(x[keep], y[keep])
        resid = np.abs(np.hypot(x - cx, y - cy) - r)
        tol = max(3.0, 3 * float(np.median(resid[keep])) * 1.4826)
        keep = ok & (resid < tol)
    if keep.sum() < n_rays * 0.4:
        raise NoPlateError("dish rim is not a circle")
    cx, cy, r = fit_circle(x[keep], y[keep])
    if abs(r - r_nominal) > search:
        raise NoPlateError(f"dish rim radius {r:.0f} px does not match a 90 mm dish")
    # The extreme of the profile lies in the middle of the 1 mm wall.
    outer = r + RIM_WIDTH_MM / 2 * px_per_mm
    inner = outer - (RIM_WIDTH_MM + params.rim_band_mm) * px_per_mm
    return PlateMask((cx, cy), outer, inner, int(keep.sum()))

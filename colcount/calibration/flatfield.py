"""Flat-field correction per imaging mode (build plan 3.5).

Capture a dark frame (lights off) and a bright reference (empty pocket or a
diffuser, same mode, exposure and gain as the plates). The gain map scales
every pixel to the mean response, so vignetting and uneven illumination drop
out: ``corrected = (raw - dark) * gain``.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

Float = NDArray[np.float32]


def average_frames(frames: Sequence[NDArray[np.generic]]) -> Float:
    if not frames:
        raise ValueError("no frames")
    acc = np.zeros(frames[0].shape, dtype=np.float32)
    for f in frames:
        acc += np.asarray(f, dtype=np.float32)
    return acc / np.float32(len(frames))


def flat_field(
    dark: NDArray[np.generic],
    bright: NDArray[np.generic],
    smooth_sigma_px: float = 8.0,
    min_fraction: float = 0.05,
) -> Float:
    """Gain map (float32, mean 1 over valid pixels) from a dark and a bright reference.

    The bright-minus-dark response is smoothed (illumination varies slowly; this
    removes the reference's own noise and dust). Pixels whose response is below
    ``min_fraction`` of the median get gain 1 (not corrected).
    """
    if dark.shape != bright.shape:
        raise ValueError("dark and bright frames differ in shape")
    response = bright.astype(np.float32) - dark.astype(np.float32)
    if smooth_sigma_px > 0:
        response = ndimage.gaussian_filter(response, smooth_sigma_px).astype(np.float32)
    med = float(np.median(response))
    if med <= 0:
        raise ValueError("bright reference is not brighter than the dark frame")
    valid = response > min_fraction * med
    gain = np.ones_like(response)
    gain[valid] = np.float32(float(response[valid].mean())) / response[valid]
    return gain


def apply_flat_field(img: NDArray[np.generic], dark: NDArray[np.generic], gain: Float) -> Float:
    """Corrected image as float32 (counts relative to the mean response)."""
    return (img.astype(np.float32) - dark.astype(np.float32)) * gain

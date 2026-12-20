"""Preprocessing (build plan 4.2): flat field, background, normalisation, polarity.

Output is a float32 "signal" image in which colonies are always bright on a
background of ~0, expressed as a fraction of the local background:

- objects darker than the agar (colonies in backlight): ``(bg - img) / bg``
- objects brighter (colonies in darkfield/top light, plaques in a lawn):
  ``(img - bg) / bg``

The background is estimated at reduced resolution with a morphological
filter larger than any colony (a closing for dark objects, an opening for
bright ones) and smoothed back to full size.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from colcount.analysis.params import AnalysisParams, Polarity

Float = NDArray[np.float32]


@dataclass(frozen=True)
class Preprocessed:
    signal: Float  # colonies bright, background ~0 (relative units)
    background: Float  # estimated background, counts
    noise: float  # robust sigma of the signal inside the mask


def polarity_for(mode: str, count_type: str = "CFU") -> Polarity:
    """Which way objects deviate from the background for a light mode and count type."""
    base = mode.split()[0].upper() if mode else "BL"
    if count_type.upper() == "PFU":
        # Plaques are clear holes in a turbid lawn: brighter in backlight.
        return "bright" if base == "BL" else "dark"
    return "dark" if base == "BL" else "bright"


def estimate_background(
    img: NDArray[np.generic],
    mask: NDArray[np.bool_],
    polarity: Polarity,
    um_per_px: float,
    params: AnalysisParams,
) -> Float:
    f = params.background_downsample
    data = np.asarray(img, dtype=np.float32)
    rows, cols = data.shape
    pr, pc = (-rows) % f, (-cols) % f
    padded = np.pad(data, ((0, pr), (0, pc)), mode="edge")
    small = padded.reshape(padded.shape[0] // f, f, padded.shape[1] // f, f).mean(axis=(1, 3))
    msmall = np.pad(mask, ((0, pr), (0, pc)), mode="edge").reshape(
        small.shape[0], f, small.shape[1], f
    )
    msmall = msmall.mean(axis=(1, 3)) > 0.5
    # Outside the plate, use the median plate level so the rim does not leak in.
    fill = float(np.median(small[msmall])) if msmall.any() else float(np.median(small))
    small = np.where(msmall, small, fill)
    size = max(3, round(params.background_kernel_mm * 1000 / um_per_px / f) | 1)
    if polarity == "dark":
        bg_small = ndimage.grey_closing(small, size=(size, size))
    else:
        bg_small = ndimage.grey_opening(small, size=(size, size))
    bg_small = ndimage.uniform_filter(bg_small, size=size)
    bg = ndimage.zoom(bg_small, f, order=1)[:rows, :cols]
    out: Float = np.maximum(bg.astype(np.float32), np.float32(1.0))
    return out


def preprocess(
    img: NDArray[np.generic],
    mask: NDArray[np.bool_],
    polarity: Polarity,
    um_per_px: float,
    params: AnalysisParams | None = None,
    dark: NDArray[np.generic] | None = None,
    gain: Float | None = None,
) -> Preprocessed:
    params = params or AnalysisParams()
    data = np.asarray(img, dtype=np.float32)
    if dark is not None and gain is not None:
        data = (data - np.asarray(dark, dtype=np.float32)) * gain
    bg = estimate_background(data, mask, polarity, um_per_px, params)
    signal = (bg - data) / bg if polarity == "dark" else (data - bg) / bg
    signal = np.where(mask, signal, np.float32(0.0)).astype(np.float32)
    vals = signal[mask]
    med = float(np.median(vals)) if vals.size else 0.0
    noise = float(np.median(np.abs(vals - med)) * 1.4826) if vals.size else 0.0
    return Preprocessed(signal, bg, noise)

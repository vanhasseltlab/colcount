"""Segmentation (build plan 4.3) and splitting of touching colonies (4.4).

Threshold the normalised signal at max(k x noise, min contrast), fill holes,
drop objects smaller than the minimum colony. Blobs that are much larger than
a typical colony or not convex enough are split with a distance transform,
h-maxima seeds and a watershed, each in its own bounding box (cheap even for
a 12 MP image).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage
from skimage.morphology import h_maxima
from skimage.segmentation import watershed

from colcount.analysis.params import AnalysisParams

Labels = NDArray[np.int32]


@dataclass(frozen=True)
class Segmentation:
    labels: Labels  # 0 = background, 1..n colonies
    count: int
    threshold: float
    split_blobs: int  # blobs that were split
    from_split: int  # colonies that came out of a split
    low_solidity: int  # unsplit blobs that look merged (low solidity)

    @property
    def merged_fraction(self) -> float:
        return (self.from_split + self.low_solidity) / self.count if self.count else 0.0


def min_area_px(params: AnalysisParams, um_per_px: float) -> int:
    d = params.min_colony_diameter_mm * 1000 / um_per_px
    return max(4, int(math.pi * (d / 2) ** 2))


def threshold_signal(
    signal: NDArray[np.float32], mask: NDArray[np.bool_], noise: float, params: AnalysisParams,
    um_per_px: float,
) -> tuple[NDArray[np.bool_], float]:  # fmt: skip
    thr = max(params.threshold_sigma * noise, params.min_contrast)
    binary = (signal > thr) & mask
    binary = ndimage.binary_fill_holes(binary)
    labels, n = ndimage.label(binary)
    if n:
        sizes = ndimage.sum_labels(binary, labels, np.arange(1, n + 1))
        keep = np.zeros(n + 1, dtype=bool)
        keep[1:] = sizes >= min_area_px(params, um_per_px)
        binary = keep[labels]
    return binary, float(thr)


def segment(
    signal: NDArray[np.float32],
    mask: NDArray[np.bool_],
    noise: float,
    um_per_px: float,
    params: AnalysisParams | None = None,
) -> Segmentation:
    params = params or AnalysisParams()
    binary, thr = threshold_signal(signal, mask, noise, params, um_per_px)
    blobs, n = ndimage.label(binary)
    out = np.zeros(blobs.shape, dtype=np.int32)
    if n == 0:
        return Segmentation(out, 0, thr, 0, 0, 0)

    from skimage.measure import regionprops

    props = regionprops(blobs)
    areas = np.array([pr.area for pr in props], dtype=float)
    solidity = np.array([pr.solidity for pr in props], dtype=float)
    # Typical single colony: the median of the round, solid blobs (merged blobs are
    # less solid), so a plate full of touching pairs still has the right reference.
    solid = solidity >= params.single_solidity
    typical_area = float(np.median(areas[solid] if solid.sum() >= 5 else areas))
    typical_r = math.sqrt(typical_area / math.pi)
    h = max(params.split_min_h_px, params.split_h_fraction * typical_r)

    next_label = 1
    split_blobs = from_split = low_solidity = 0
    for pr, area, sol in zip(props, areas, solidity, strict=True):
        r0, c0, r1, c1 = pr.bbox
        sl = (
            slice(max(r0 - 1, 0), min(r1 + 1, blobs.shape[0])),
            slice(max(c0 - 1, 0), min(c1 + 1, blobs.shape[1])),
        )
        region = blobs[sl] == pr.label
        candidate = area > params.split_area_factor * typical_area or sol < params.split_solidity
        if candidate:
            dist = ndimage.distance_transform_edt(region)
            seeds = h_maxima(dist, h)
            markers, parts = ndimage.label(seeds & region)
            landscape = -dist
            # Shape alone cannot separate a small colony leaning on a big one (no
            # distance maximum of its own); colony domes in the signal can. Use
            # whichever finds more colonies.
            smooth = ndimage.gaussian_filter(signal[sl], params.split_intensity_sigma_px)
            h_sig = max(params.split_intensity_h, 2 * noise)
            i_seeds = h_maxima(np.where(region, smooth, 0).astype(np.float32), h_sig)
            i_markers, i_parts = ndimage.label(i_seeds & region)
            if i_parts > parts:
                markers, parts, landscape = i_markers, i_parts, -smooth
            if parts > 1:
                ws = watershed(landscape, markers, mask=region)
                target = out[sl]
                for k in range(1, parts + 1):
                    target[ws == k] = next_label
                    next_label += 1
                split_blobs += 1
                from_split += parts
                continue
            if sol < params.merged_solidity:
                low_solidity += 1
        out[sl][region] = next_label
        next_label += 1
    return Segmentation(out, next_label - 1, thr, split_blobs, from_split, low_solidity)

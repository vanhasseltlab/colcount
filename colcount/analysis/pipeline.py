"""``analyze()``: the counting pipeline for one image (build plan 4.7, architecture §3.4).

Independent of the UI and the camera: ndarray in, :class:`AnalysisResult` out.
The result carries the algorithm version and a hash of the parameters, so
the same input with the same parameters is reproducible and recognisable.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from colcount.analysis.layouts import GridLayout, count_regions, detect_grid
from colcount.analysis.mask import NoPlateError, PlateMask, find_plate
from colcount.analysis.measure import Colony, measure_colonies
from colcount.analysis.params import ALGORITHM_VERSION, AnalysisParams
from colcount.analysis.preprocess import polarity_for, preprocess
from colcount.analysis.qc import QcInputs, exposure_stats, is_unusable, lawn_check, qc_flags
from colcount.analysis.segmenter import get_segmenter
from colcount.analysis.spiral import SpiralError, SpiralLayout, count_spiral, find_zero_angle
from colcount.calibration.fiducials import CalibrationError, apply_affine, fit_affine
from colcount.calibration.geometry import FIDUCIALS_MM, NOMINAL_UM_PER_PX
from colcount.calibration.record import CalibrationRecord

log = logging.getLogger(__name__)


@dataclass
class AnalysisResult:
    count: int
    flags: list[str]
    colonies: list[Colony]
    region: str = "plate"
    merged_fraction: float = 0.0
    coverage: float = 0.0
    plate_center: tuple[float, float] | None = None
    plate_radius_px: float | None = None
    counting_radius_px: float | None = None
    threshold: float = 0.0
    noise: float = 0.0
    drift_warnings: list[str] = field(default_factory=list)
    timing_s: dict[str, float] = field(default_factory=dict)
    algorithm_version: str = ALGORITHM_VERSION
    params_hash: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    segmenter: str = "classical: no model configured"
    #: Spot plates: per spot {"name", "count", "x_px", "y_px", "r_px", "colonies"}.
    regions: list[dict[str, Any]] = field(default_factory=list)
    flags_extra: dict[str, Any] = field(default_factory=dict)
    labels: NDArray[np.int32] | None = field(default=None, repr=False, compare=False)

    @property
    def unusable(self) -> bool:
        return is_unusable(self.flags)

    @property
    def runtime_s(self) -> float:
        return self.timing_s.get("total", 0.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "flags": list(self.flags),
            "region": self.region,
            "merged_fraction": round(self.merged_fraction, 4),
            "coverage": round(self.coverage, 5),
            "plate_center": list(self.plate_center) if self.plate_center else None,
            "plate_radius_px": self.plate_radius_px,
            "counting_radius_px": self.counting_radius_px,
            "threshold": self.threshold,
            "noise": self.noise,
            "drift_warnings": list(self.drift_warnings),
            "timing_s": {k: round(v, 4) for k, v in self.timing_s.items()},
            "algorithm_version": self.algorithm_version,
            "params_hash": self.params_hash,
            "params": self.params,
            "error": self.error,
            "colonies": [c.to_dict() for c in self.colonies],
            "segmenter": self.segmenter,
            "regions": self.regions,
            "flags_extra": self.flags_extra,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=1)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> AnalysisResult:
        return cls(
            count=d["count"],
            flags=list(d["flags"]),
            colonies=[Colony(**c) for c in d.get("colonies", [])],
            region=d.get("region", "plate"),
            merged_fraction=d.get("merged_fraction", 0.0),
            coverage=d.get("coverage", 0.0),
            plate_center=tuple(d["plate_center"]) if d.get("plate_center") else None,
            plate_radius_px=d.get("plate_radius_px"),
            counting_radius_px=d.get("counting_radius_px"),
            threshold=d.get("threshold", 0.0),
            noise=d.get("noise", 0.0),
            drift_warnings=list(d.get("drift_warnings", [])),
            timing_s=dict(d.get("timing_s", {})),
            algorithm_version=d.get("algorithm_version", ""),
            params_hash=d.get("params_hash", ""),
            params=dict(d.get("params", {})),
            error=d.get("error", ""),
            segmenter=d.get("segmenter", ""),
            regions=list(d.get("regions", [])),
            flags_extra=dict(d.get("flags_extra", {})),
        )


def _expected_center(calibration: CalibrationRecord | None) -> tuple[float, float] | None:
    if calibration is None:
        return None
    to_px = fit_affine(np.array(FIDUCIALS_MM), calibration.fiducials)
    x, y = apply_affine(to_px, np.array([[0.0, 0.0]]))[0]
    return float(x), float(y)


def analyze(
    image: NDArray[np.generic],
    mode: str = "BL",
    count_type: str = "CFU",
    calibration: CalibrationRecord | None = None,
    params: AnalysisParams | None = None,
    flat_field: tuple[NDArray[np.generic], NDArray[np.float32]] | None = None,
    keep_labels: bool = False,
    layout: GridLayout | SpiralLayout | None = None,
    detect_layout: bool = True,
) -> AnalysisResult:
    """Count colonies on a plate image; with ``layout``, also per spot (build plan 8.4)."""
    params = params or AnalysisParams()
    t_start = time.perf_counter()
    timing: dict[str, float] = {}
    base: dict[str, Any] = {"params_hash": params.hash(), "params": params.to_dict()}
    um = calibration.um_per_px if calibration else NOMINAL_UM_PER_PX

    def lap(name: str, t0: float) -> float:
        now = time.perf_counter()
        timing[name] = now - t0
        return now

    t = t_start
    # Drift / focus against the calibration (marks are outside the plate).
    drift: list[str] = []
    focus_ratio: float | None = None
    if calibration is not None:
        from colcount.calibration.drift import compare, measure_image

        try:
            geo = measure_image(image, calibration)
            for w in compare(geo, calibration):
                if w.kind != "focus":
                    drift.append(str(w))
            # The reference is a backlight frame: other modes light the marks differently.
            reference = calibration.comparable_focus
            if reference and mode.split()[0].upper() == "BL":
                focus_ratio = geo.focus / reference
        except CalibrationError as exc:
            drift.append(f"fiducials_missing: {exc}")
    t = lap("calibration_check", t)

    try:
        rim: Literal["dark", "bright"] = "dark" if mode.split()[0].upper() == "BL" else "bright"
        plate = find_plate(image, um, params, _expected_center(calibration), rim=rim)
    except NoPlateError as exc:
        timing["total"] = time.perf_counter() - t_start
        flags = qc_flags(
            QcInputs(0, 0.0, 0.0, 0.0, 0.0, focus_ratio, drift, plate_found=False), params
        )
        return AnalysisResult(
            0, list(flags), [], drift_warnings=drift, timing_s=timing, error=str(exc), **base
        )
    t = lap("plate_mask", t)

    sl = plate.bbox(image.shape)
    crop = np.asarray(image)[sl]
    offset = np.array([sl[1].start, sl[0].start], dtype=float)
    local = PlateMask(
        (plate.center[0] - offset[0], plate.center[1] - offset[1]),
        plate.radius_px, plate.inner_radius_px, plate.rim_points,
    )  # fmt: skip
    mask = local.mask(crop.shape)
    saturated, median_level = exposure_stats(crop, mask, params.full_scale)

    dark = gain = None
    if flat_field is not None:
        dark, gain = np.asarray(flat_field[0])[sl], flat_field[1][sl]
    pre = preprocess(crop, mask, polarity_for(mode, count_type), um, params, dark, gain)
    t = lap("preprocess", t)

    segmenter, segmenter_note = get_segmenter()
    seg = segmenter.segment(pre.signal, mask, pre.noise, um, params)
    t = lap("segment", t)

    colonies = measure_colonies(seg.labels, pre.signal, um)
    colonies = [
        Colony(c.label, c.x + offset[0], c.y + offset[1], c.area_px, c.diameter_px, c.diameter_mm,
               c.circularity, c.mean_signal)
        for c in colonies
    ]  # fmt: skip
    t = lap("measure", t)

    mask_area = float(mask.sum())
    coverage = float(np.count_nonzero(seg.labels)) / mask_area if mask_area else 0.0
    flags = qc_flags(
        QcInputs(
            seg.count, coverage, seg.merged_fraction, saturated, median_level, focus_ratio, drift
        ),
        params,
    )
    regions: list[dict[str, Any]] = []
    if isinstance(layout, SpiralLayout):
        zero = 0.0
        if detect_layout:
            try:
                zero = find_zero_angle(image, plate.center, um)
            except SpiralError as exc:
                # qc_flags has already run, so flag it here: without the mark
                # every sector is rotated by the true stage angle.
                drift.append(f"zero_mark_missing: {exc}")
                if "drift" not in flags:
                    flags.append("drift")
        for sc in count_spiral(colonies, layout, plate.center, um, zero):
            regions.append({
                "name": sc.name, "count": sc.count, "r_inner_mm": sc.r_inner_mm,
                "r_outer_mm": sc.r_outer_mm, "angle_from_deg": round(sc.angle_from_deg + zero, 2),
                "angle_to_deg": round(sc.angle_to_deg + zero, 2),
                "volume_ul": round(sc.volume_ul, 4),
                "colonies": [[round(c.x, 2), round(c.y, 2), round(c.diameter_px, 2)]
                             for c in sc.colonies],
            })  # fmt: skip
    elif layout is not None:
        grid = layout
        if detect_layout:
            grid = detect_grid(pre.signal, layout, local.center, um)
        for rc in count_regions(colonies, grid, plate.center, um):
            x, y, r = rc.spot.to_px(plate.center, um)
            regions.append({
                "name": rc.spot.name, "count": rc.count, "x_px": round(x, 1),
                "y_px": round(y, 1), "r_px": round(r, 1),
                "colonies": [[round(c.x, 2), round(c.y, 2), round(c.diameter_px, 2)]
                             for c in rc.colonies],
            })  # fmt: skip
    extra: dict[str, Any] = {}
    if count_type.upper() == "PFU":
        extra = dict(lawn_check(image, plate.mask(image.shape), plate.center, plate.radius_px, um,
                                mode, count_type, coverage, params.tntc_coverage))  # fmt: skip
    if extra.get("no_lawn"):
        flags.append("no_lawn")
    if extra.get("confluent_lysis"):
        flags.append("confluent_lysis")
    labels = None
    if keep_labels:
        labels = np.zeros(image.shape[:2], dtype=np.int32)
        labels[sl] = seg.labels
    timing["total"] = time.perf_counter() - t_start
    return AnalysisResult(
        count=seg.count,
        flags=list(flags),
        colonies=colonies,
        merged_fraction=seg.merged_fraction,
        coverage=coverage,
        plate_center=plate.center,
        plate_radius_px=plate.radius_px,
        counting_radius_px=plate.inner_radius_px,
        threshold=seg.threshold,
        noise=pre.noise,
        drift_warnings=drift,
        timing_s=timing,
        labels=labels,
        segmenter=segmenter_note,
        regions=regions,
        flags_extra=extra,
        **base,
    )


def render_overlay(
    image: NDArray[np.generic], result: AnalysisResult, path: Path, scale: float = 0.25
) -> Path:
    """PNG with the counting circle, a marker per colony and the count."""
    from PIL import Image, ImageDraw

    img = np.asarray(image, dtype=np.float32)
    step = max(1, round(1 / scale))
    small = img[::step, ::step]
    lo, hi = np.percentile(small, [0.5, 99.5])
    gray = np.clip((small - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
    pil = Image.fromarray(gray, mode="L").convert("RGB")
    draw = ImageDraw.Draw(pil)
    s = 1 / step
    if result.plate_center and result.counting_radius_px:
        cx, cy = result.plate_center
        r = result.counting_radius_px
        draw.ellipse(
            [(cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s],
            outline=(60, 120, 255),
            width=2,
        )
    for c in result.colonies:
        r = max(c.diameter_px / 2 * s + 1.5, 2.5)
        draw.ellipse(
            [c.x * s - r, c.y * s - r, c.x * s + r, c.y * s + r], outline=(255, 60, 60), width=1
        )
    label = f"{result.count} colonies" + (f"  [{', '.join(result.flags)}]" if result.flags else "")
    draw.rectangle([0, 0, 12 + 7 * len(label), 22], fill=(0, 0, 0))
    draw.text((6, 5), label, fill=(255, 255, 0))
    path.parent.mkdir(parents=True, exist_ok=True)
    pil.save(path)
    return path


def fit_layout(
    image: NDArray[np.generic],
    layout: GridLayout,
    mode: str = "BL",
    count_type: str = "CFU",
    calibration: CalibrationRecord | None = None,
    params: AnalysisParams | None = None,
) -> tuple[GridLayout, tuple[float, float], float]:
    """Spot auto-detect helper (build plan 8.2): the layout moved onto the spots.

    Returns the fitted layout, the plate centre (px) and the scale (µm/px), which
    the region editor needs to draw the spots.
    """
    params = params or AnalysisParams()
    um = calibration.um_per_px if calibration else NOMINAL_UM_PER_PX
    rim: Literal["dark", "bright"] = "dark" if mode.split()[0].upper() == "BL" else "bright"
    plate = find_plate(image, um, params, _expected_center(calibration), rim=rim)
    sl = plate.bbox(image.shape)
    crop = np.asarray(image)[sl]
    local_center = (plate.center[0] - sl[1].start, plate.center[1] - sl[0].start)
    local = PlateMask(local_center, plate.radius_px, plate.inner_radius_px, plate.rim_points)
    pre = preprocess(crop, local.mask(crop.shape), polarity_for(mode, count_type), um, params)
    return detect_grid(pre.signal, layout, local_center, um), plate.center, um

"""Synthetic plate images with ground truth (build plan 1.2).

Used by :class:`~colcount.devices.sim_camera.SimCamera` and by every test that
needs an image: calibration (fiducials, scale bar, focus, tilt, vignetting) and
analysis (colony counts, sizes, touching colonies).

Geometry follows ``docs/hardware_revC.md``: 4024 x 3036 px, ~33 µm/px, a
90 mm dish in a 95.5 mm pocket centred in the field, three fiducial dots, a
30 mm scale bar and a 0° mark on the stage around the pocket. Positions are
defined in millimetres in a stage frame centred on the pocket (x to the right,
y down, as in the image) and mapped to pixels with the nominal scale and an
optional affine transform (camera tilt, rotation, shift).

Everything is deterministic for a given :class:`PlateSpec` including its seed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from colcount.calibration.geometry import (
    FIDUCIAL_DIAMETER_MM,
    FIDUCIALS_MM,
    IMAGE_SHAPE,
    NOMINAL_UM_PER_PX,
    PLATE_DIAMETER_MM,
    POCKET_DIAMETER_MM,
    RIM_WIDTH_MM,
    SCALE_BAR_LENGTH_MM,
    SCALE_BAR_MM,
    SCALE_BAR_WIDTH_MM,
    ZERO_MARK_MM,
)

FULL_SCALE = 4095  # 12-bit data in a 16-bit container

__all__ = [
    "FIDUCIALS_MM",
    "FIDUCIAL_DIAMETER_MM",
    "FULL_SCALE",
    "IMAGE_SHAPE",
    "MODE_LEVELS",
    "NOMINAL_UM_PER_PX",
    "PLATE_DIAMETER_MM",
    "POCKET_DIAMETER_MM",
    "RIM_WIDTH_MM",
    "SCALE_BAR_LENGTH_MM",
    "SCALE_BAR_MM",
    "SCALE_BAR_WIDTH_MM",
    "ZERO_MARK_MM",
    "GroundTruth",
    "Levels",
    "PlateSpec",
    "SynthImage",
    "expose",
    "generate",
    "generate_scene",
    "place_colonies",
]

Mode = Literal["BL", "DF", "TOP", "OFF"]
Array = NDArray[np.float32]


@dataclass(frozen=True)
class Levels:
    """Scene radiance at the reference exposure, as a fraction of full scale."""

    stage: float
    pocket: float
    agar: float
    rim: float
    marks: float
    colony_contrast: float  # relative change of agar level at a colony centre
    colonies_bright: bool


#: Default appearance per light mode. BL: colonies dark on bright agar.
#: DF and TOP: dark background, colonies bright.
MODE_LEVELS: dict[str, Levels] = {
    "BL": Levels(0.22, 0.55, 0.60, 0.25, 0.03, 0.55, colonies_bright=False),
    "DF": Levels(0.04, 0.03, 0.05, 0.30, 0.20, 6.0, colonies_bright=True),
    "TOP": Levels(0.30, 0.10, 0.18, 0.35, 0.03, 2.0, colonies_bright=True),
    "OFF": Levels(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, colonies_bright=False),
}


@dataclass(frozen=True)
class PlateSpec:
    """What to draw. All lengths in mm unless named ``_px``."""

    n_colonies: int = 100
    colony_diameter_mm: float = 1.0
    diameter_cv: float = 0.2
    #: Fraction of colonies that belong to touching groups (pairs and triplets).
    touching_fraction: float = 0.0
    #: Group sizes used for touching colonies.
    cluster_sizes: tuple[int, ...] = (2, 3)
    #: Centre distance of touching neighbours as a fraction of the sum of their radii.
    touch_overlap: tuple[float, float] = (0.75, 0.92)
    #: Free space kept between colonies that are not meant to touch.
    min_gap_mm: float = 0.3
    #: Colonies stay this far inside the dish wall (rim band excluded by the analysis).
    edge_margin_mm: float = 4.0
    mode: Mode = "BL"
    levels: Levels | None = None  # None = MODE_LEVELS[mode]
    seed: int = 0
    shape: tuple[int, int] = IMAGE_SHAPE
    um_per_px: float = NOMINAL_UM_PER_PX
    #: Dish offset inside the pocket (mm); the pocket allows up to ~2.7 mm.
    plate_offset_mm: tuple[float, float] = (0.0, 0.0)
    #: 2x3 affine applied after the nominal scale: [[a, b, tx], [c, d, ty]], pixel units.
    #: None = identity. Models camera tilt, rotation and shift.
    affine: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
    vignetting: float = 0.15  # relative fall-off in the image corners
    blur_sigma_px: float = 0.0
    noise: bool = True
    read_noise: float = 2.0  # counts
    counts_per_electron: float = 0.25
    draw_marks: bool = True
    draw_plate: bool = True
    #: Extra dark dots (dirt, a stray colony) on the stage: (x_mm, y_mm, diameter_mm).
    specks_mm: tuple[tuple[float, float, float], ...] = ()
    #: Spot plates: colonies only inside these circles, (x_mm, y_mm, diameter_mm, n).
    #: When given, ``n_colonies`` is ignored.
    spots_mm: tuple[tuple[float, float, float, int], ...] = ()


@dataclass(frozen=True)
class GroundTruth:
    """Where everything was drawn, in pixel coordinates (x = column, y = row)."""

    colonies: NDArray[np.float64]  # (N, 3): x, y, radius_px
    groups: NDArray[np.int64]  # (N,): touching-group id; singles have their own id
    plate_center_px: tuple[float, float]
    plate_radius_px: float
    pocket_radius_px: float
    fiducials_px: NDArray[np.float64]  # (3, 2)
    scale_bar_px: NDArray[np.float64]  # (2, 2) end points of the centre line
    zero_mark_px: tuple[float, float]
    um_per_px: float  # effective mean scale including the affine
    spec: PlateSpec = field(repr=False)

    @property
    def count(self) -> int:
        return int(self.colonies.shape[0])

    @property
    def n_groups(self) -> int:
        return len(np.unique(self.groups)) if self.count else 0


@dataclass(frozen=True)
class SynthImage:
    image: NDArray[np.uint16]
    truth: GroundTruth


class _Geometry:
    """Stage frame (mm) to pixel mapping."""

    def __init__(self, spec: PlateSpec) -> None:
        rows, cols = spec.shape
        self.shape = spec.shape
        self.mm_per_px = spec.um_per_px / 1000.0
        self.center = np.array([(cols - 1) / 2.0, (rows - 1) / 2.0])
        if spec.affine is None:
            m = np.eye(2)
            t = np.zeros(2)
        else:
            a = np.asarray(spec.affine, dtype=float)
            m, t = a[:, :2], a[:, 2]
        self.m = m
        self.t = t
        self.m_inv = np.linalg.inv(m)
        self.scale = math.sqrt(abs(float(np.linalg.det(m))))  # mean px per nominal px

    def to_px(self, pts_mm: NDArray[np.float64]) -> NDArray[np.float64]:
        p = np.atleast_2d(np.asarray(pts_mm, dtype=float)) / self.mm_per_px
        out: NDArray[np.float64] = p @ self.m.T + self.center + self.t
        return out

    def bbox(self, x0: float, x1: float, y0: float, y1: float, pad: int = 3) -> tuple[slice, slice]:
        corners = self.to_px(np.array([[x0, y0], [x1, y0], [x0, y1], [x1, y1]]))
        rows, cols = self.shape
        c0 = max(math.floor(corners[:, 0].min()) - pad, 0)
        c1 = min(math.ceil(corners[:, 0].max()) + pad + 1, cols)
        r0 = max(math.floor(corners[:, 1].min()) - pad, 0)
        r1 = min(math.ceil(corners[:, 1].max()) + pad + 1, rows)
        return slice(r0, max(r0, r1)), slice(c0, max(c0, c1))

    def mm_grid(self, rs: slice, cs: slice) -> tuple[Array, Array]:
        yy, xx = np.mgrid[rs, cs].astype(np.float32)
        px = np.stack([xx - self.center[0] - self.t[0], yy - self.center[1] - self.t[1]])
        mi = self.m_inv.astype(np.float32)
        x_mm = (mi[0, 0] * px[0] + mi[0, 1] * px[1]) * self.mm_per_px
        y_mm = (mi[1, 0] * px[0] + mi[1, 1] * px[1]) * self.mm_per_px
        return x_mm.astype(np.float32), y_mm.astype(np.float32)

    def coverage(self, signed_distance_mm: Array) -> Array:
        """Anti-aliased coverage from a signed distance (negative inside)."""
        sd_px = signed_distance_mm / np.float32(self.mm_per_px * self.scale)
        return np.clip(np.float32(0.5) - sd_px, 0.0, 1.0).astype(np.float32)


def _paint(img: Array, sl: tuple[slice, slice], cov: Array, level: float) -> None:
    region = img[sl]
    region += (np.float32(level) - region) * cov


def _paint_disc(img: Array, g: _Geometry, cx: float, cy: float, r: float, level: float) -> None:
    sl = g.bbox(cx - r, cx + r, cy - r, cy + r)
    x, y = g.mm_grid(*sl)
    _paint(img, sl, g.coverage(np.hypot(x - cx, y - cy) - np.float32(r)), level)


def _paint_ring(
    img: Array, g: _Geometry, cx: float, cy: float, r_in: float, r_out: float, level: float
) -> None:
    sl = g.bbox(cx - r_out, cx + r_out, cy - r_out, cy + r_out)
    x, y = g.mm_grid(*sl)
    d = np.hypot(x - cx, y - cy)
    _paint(img, sl, g.coverage(np.maximum(np.float32(r_in) - d, d - np.float32(r_out))), level)


def _paint_rect(
    img: Array, g: _Geometry, x0: float, x1: float, y0: float, y1: float, level: float
) -> None:
    sl = g.bbox(x0, x1, y0, y1)
    x, y = g.mm_grid(*sl)
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    qx = np.abs(x - np.float32(cx)) - np.float32(hx)
    qy = np.abs(y - np.float32(cy)) - np.float32(hy)
    outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    inside = np.minimum(np.maximum(qx, qy), 0)
    _paint(img, sl, g.coverage((outside + inside).astype(np.float32)), level)


def place_colonies(
    spec: PlateSpec, rng: np.random.Generator
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """Colony centres and radii in mm (dish frame, origin at the dish centre) and group ids."""
    n = sum(int(sp[3]) for sp in spec.spots_mm) if spec.spots_mm else spec.n_colonies
    spot_of = [i for i, sp in enumerate(spec.spots_mm) for _ in range(int(sp[3]))]
    if n < 0:
        raise ValueError("n_colonies must be >= 0")
    mean_r = spec.colony_diameter_mm / 2.0
    if spec.diameter_cv > 0:
        sigma = math.sqrt(math.log1p(spec.diameter_cv**2))
        radii = mean_r * rng.lognormal(-(sigma**2) / 2, sigma, size=n)
    else:
        radii = np.full(n, mean_r)
    radii = np.clip(radii, 0.3 * mean_r, 3.0 * mean_r)

    # Split into groups: touching clusters first, then singles.
    sizes: list[int] = []
    n_touch = round(spec.touching_fraction * n)
    remaining = n_touch
    while remaining >= min(spec.cluster_sizes):
        options = [s for s in spec.cluster_sizes if s <= remaining]
        s = int(rng.choice(options))
        sizes.append(s)
        remaining -= s
    sizes.extend([1] * (n - sum(sizes)))

    max_r = PLATE_DIAMETER_MM / 2.0 - spec.edge_margin_mm
    xy = np.zeros((n, 2))
    r_out = np.zeros(n)
    groups = np.zeros(n, dtype=np.int64)
    placed = 0
    gap = spec.min_gap_mm

    def clear_of_others(p: NDArray[np.float64], r: float, upto: int) -> bool:
        if upto == 0:
            return True
        d = np.hypot(xy[:upto, 0] - p[0], xy[:upto, 1] - p[1])
        return bool(np.all(d >= r_out[:upto] + r + gap))

    def random_point(r: float) -> NDArray[np.float64]:
        if spot_of:
            sx, sy, sd, _ = spec.spots_mm[spot_of[placed]]
            rr = max(sd / 2 - r, 0.0) * math.sqrt(rng.random())
            a = rng.random() * 2 * math.pi
            return np.array([sx + rr * math.cos(a), sy + rr * math.sin(a)])
        rr = (max_r - r) * math.sqrt(rng.random())
        a = rng.random() * 2 * math.pi
        return np.array([rr * math.cos(a), rr * math.sin(a)])

    for gid, size in enumerate(sizes):
        for _attempt in range(5000):
            members_xy: list[NDArray[np.float64]] = []
            members_r: list[float] = []
            r0 = float(radii[placed])
            p0 = random_point(r0)
            if not clear_of_others(p0, r0, placed):
                continue
            members_xy.append(p0)
            members_r.append(r0)
            ok = True
            for k in range(1, size):
                rk = float(radii[placed + k])
                for _inner in range(50):
                    j = int(rng.integers(len(members_xy)))
                    dist = (members_r[j] + rk) * rng.uniform(*spec.touch_overlap)
                    a = rng.random() * 2 * math.pi
                    pk = members_xy[j] + dist * np.array([math.cos(a), math.sin(a)])
                    if math.hypot(*pk) > max_r - rk or not clear_of_others(pk, rk, placed):
                        continue
                    # Within the group: touch at least one, do not swallow any.
                    dm = [math.hypot(*(pk - q)) for q in members_xy]
                    if all(d >= 0.6 * (rq + rk) for d, rq in zip(dm, members_r, strict=True)):
                        members_xy.append(pk)
                        members_r.append(rk)
                        break
                else:
                    ok = False
                    break
            if not ok:
                continue
            for k in range(size):
                xy[placed + k] = members_xy[k]
                r_out[placed + k] = members_r[k]
                groups[placed + k] = gid
            placed += size
            break
        else:
            raise ValueError(
                f"cannot place {n} colonies of {spec.colony_diameter_mm} mm on the plate; "
                f"placed {placed}"
            )
    return np.column_stack([xy, r_out]), groups


def generate_scene(spec: PlateSpec) -> tuple[Array, GroundTruth]:
    """Noise-free scene radiance (float32, fraction of full scale) and ground truth."""
    rng = np.random.default_rng(np.random.SeedSequence(spec.seed).spawn(2)[0])
    g = _Geometry(spec)
    lv = spec.levels or MODE_LEVELS[spec.mode]
    img = np.full(spec.shape, lv.stage, dtype=np.float32)

    ox, oy = spec.plate_offset_mm
    r_plate = PLATE_DIAMETER_MM / 2.0
    colonies_mm, groups = place_colonies(spec, rng)

    if spec.draw_plate:
        _paint_disc(img, g, 0.0, 0.0, POCKET_DIAMETER_MM / 2.0, lv.pocket)
        _paint_disc(img, g, ox, oy, r_plate, lv.agar)
        _paint_ring(img, g, ox, oy, r_plate - RIM_WIDTH_MM, r_plate, lv.rim)

    centers_px = g.to_px(colonies_mm[:, :2] + np.array([ox, oy])) if len(colonies_mm) else None
    radii_px = colonies_mm[:, 2] / g.mm_per_px * g.scale
    if centers_px is not None and spec.draw_plate:
        layer = np.zeros(spec.shape, dtype=np.float32)
        rows, cols = spec.shape
        for (cx, cy), r in zip(centers_px, radii_px, strict=True):
            r0 = max(int(cy - r) - 2, 0)
            r1 = min(int(cy + r) + 3, rows)
            c0 = max(int(cx - r) - 2, 0)
            c1 = min(int(cx + r) + 3, cols)
            yy, xx = np.mgrid[r0:r1, c0:c1].astype(np.float32)
            d = np.hypot(xx - np.float32(cx), yy - np.float32(cy))
            cov = np.clip(np.float32(r + 0.5) - d, 0.0, 1.0)
            dome = np.sqrt(np.clip(1.0 - (d / np.float32(r)) ** 2, 0.0, 1.0))
            prof = cov * (np.float32(0.75) + np.float32(0.25) * dome)
            np.maximum(layer[r0:r1, c0:c1], prof, out=layer[r0:r1, c0:c1])
        if lv.colonies_bright:
            img += np.float32(lv.colony_contrast * lv.agar) * layer
        else:
            img *= np.float32(1.0) - np.float32(lv.colony_contrast) * layer

    if spec.draw_marks:
        for fx, fy in FIDUCIALS_MM:
            _paint_disc(img, g, fx, fy, FIDUCIAL_DIAMETER_MM / 2.0, lv.marks)
        (bx0, by0), (bx1, by1) = SCALE_BAR_MM
        hw = SCALE_BAR_WIDTH_MM / 2.0
        _paint_rect(img, g, bx0 - hw, bx1 + hw, by0, by1, lv.marks)
        _paint_rect(img, g, *ZERO_MARK_MM, lv.marks)
    for sx, sy, sd in spec.specks_mm:
        _paint_disc(img, g, sx, sy, sd / 2.0, lv.marks)

    if spec.vignetting:
        rows, cols = spec.shape
        yy, xx = np.ogrid[:rows, :cols]
        r2 = ((xx - g.center[0]) ** 2 + (yy - g.center[1]) ** 2) / (
            g.center[0] ** 2 + g.center[1] ** 2
        )
        img *= (1.0 - spec.vignetting * r2).astype(np.float32)

    if spec.blur_sigma_px > 0:
        img = ndimage.gaussian_filter(img, spec.blur_sigma_px).astype(np.float32)

    zx0, zx1, zy0, zy1 = ZERO_MARK_MM
    truth = GroundTruth(
        colonies=(
            np.column_stack([centers_px, radii_px]) if centers_px is not None else np.zeros((0, 3))
        ),
        groups=groups,
        plate_center_px=tuple(float(v) for v in g.to_px(np.array([ox, oy]))[0]),  # type: ignore[arg-type]
        plate_radius_px=r_plate / g.mm_per_px * g.scale,
        pocket_radius_px=POCKET_DIAMETER_MM / 2.0 / g.mm_per_px * g.scale,
        fiducials_px=g.to_px(np.array(FIDUCIALS_MM)),
        scale_bar_px=g.to_px(np.array(SCALE_BAR_MM)),
        zero_mark_px=tuple(
            float(v) for v in g.to_px(np.array([(zx0 + zx1) / 2, (zy0 + zy1) / 2]))[0]
        ),  # type: ignore[arg-type]
        um_per_px=spec.um_per_px / g.scale,
        spec=spec,
    )
    return img, truth


def expose(
    scene: Array,
    gain: float = 1.0,
    rng: np.random.Generator | None = None,
    read_noise: float = 2.0,
    counts_per_electron: float = 0.25,
    dark_level: float = 0.0,
) -> NDArray[np.uint16]:
    """Turn scene radiance into 12-bit counts: scale, shot + read noise, clip, quantise.

    ``gain`` is the product of the exposure ratio and the analogue gain factor.
    With ``rng=None`` the result is noise-free.
    """
    counts = scene * np.float32(gain * FULL_SCALE) + np.float32(dark_level)
    if rng is not None:
        sigma = np.sqrt(np.maximum(counts, 0) * np.float32(counts_per_electron) + read_noise**2)
        counts += sigma * rng.standard_normal(scene.shape, dtype=np.float32)
    return np.clip(np.rint(counts), 0, FULL_SCALE).astype(np.uint16)


def generate(spec: PlateSpec | None = None, **kwargs: object) -> SynthImage:
    """Synthetic 12-bit image and ground truth. ``generate(n_colonies=50, seed=3)`` works too."""
    if spec is None:
        spec = PlateSpec(**kwargs)  # type: ignore[arg-type]
    elif kwargs:
        raise TypeError("pass either a PlateSpec or keyword arguments, not both")
    scene, truth = generate_scene(spec)
    rng = (
        np.random.default_rng(np.random.SeedSequence(spec.seed).spawn(2)[1]) if spec.noise else None
    )
    image = expose(scene, 1.0, rng, spec.read_noise, spec.counts_per_electron)
    return SynthImage(image, truth)

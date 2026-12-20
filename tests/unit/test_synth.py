"""Build plan 1.2: synthetic plate generator."""

from __future__ import annotations

import math

import numpy as np
import pytest

from tests.data.synth import (
    FULL_SCALE,
    IMAGE_SHAPE,
    PlateSpec,
    generate,
    generate_scene,
    place_colonies,
)

SMALL = (760, 1006)  # quarter-size frame for fast geometry checks at 4x the pixel size


@pytest.mark.parametrize("n", [0, 1, 30, 300, 1000])
def test_ground_truth_count_equals_requested(n: int) -> None:
    rng = np.random.default_rng(0)
    colonies, groups = place_colonies(PlateSpec(n_colonies=n, colony_diameter_mm=0.8), rng)
    assert colonies.shape == (n, 3)
    assert groups.shape == (n,)


def test_full_image_shape_dtype_and_truth() -> None:
    s = generate(n_colonies=150, touching_fraction=0.2, seed=4)
    assert s.image.shape == IMAGE_SHAPE
    assert s.image.dtype == np.uint16
    assert s.image.max() <= FULL_SCALE
    assert s.truth.count == 150
    # 30 colonies in pairs/triplets: fewer groups than colonies.
    assert 150 - 30 + 10 <= s.truth.n_groups <= 150 - 30 + 15


def test_same_seed_identical_image_and_truth() -> None:
    spec = PlateSpec(n_colonies=80, touching_fraction=0.3, seed=7, blur_sigma_px=1.0)
    a, b = generate(spec), generate(spec)
    assert np.array_equal(a.image, b.image)
    assert np.array_equal(a.truth.colonies, b.truth.colonies)


def test_different_seed_differs() -> None:
    a = generate(PlateSpec(n_colonies=50, seed=1, shape=SMALL, um_per_px=132.0))
    b = generate(PlateSpec(n_colonies=50, seed=2, shape=SMALL, um_per_px=132.0))
    assert not np.array_equal(a.truth.colonies, b.truth.colonies)


def test_colonies_inside_plate_and_separated() -> None:
    s = generate(PlateSpec(n_colonies=300, seed=3, noise=False))
    t = s.truth
    cx, cy = t.plate_center_px
    xy, r = t.colonies[:, :2], t.colonies[:, 2]
    margin_px = 4.0 / (t.um_per_px / 1000)
    assert np.all(
        np.hypot(xy[:, 0] - cx, xy[:, 1] - cy) + r <= t.plate_radius_px - margin_px + 1e-6
    )
    d = np.hypot(*(xy[:, None, :] - xy[None, :, :]).transpose(2, 0, 1))
    np.fill_diagonal(d, np.inf)
    assert np.all(d >= (r[:, None] + r[None, :]))  # no touching requested: all separate


def test_touching_groups_touch() -> None:
    t = generate(PlateSpec(n_colonies=100, touching_fraction=0.4, seed=5, noise=False)).truth
    xy, r = t.colonies[:, :2], t.colonies[:, 2]
    for gid in np.unique(t.groups):
        idx = np.flatnonzero(t.groups == gid)
        if len(idx) < 2:
            continue
        for i in idx:
            others = [j for j in idx if j != i]
            dists = [math.dist(xy[i], xy[j]) for j in others]
            assert min(d - (r[i] + r[j]) for d, j in zip(dists, others, strict=True)) < 0


def test_colonies_darker_than_agar_in_backlight() -> None:
    scene, t = generate_scene(PlateSpec(n_colonies=40, seed=1, vignetting=0))
    centres = scene[t.colonies[:, 1].round().astype(int), t.colonies[:, 0].round().astype(int)]
    assert np.all(centres < 0.6 * scene.max())
    assert np.median(centres) < 0.6 * np.median(scene[1400:1600, 1900:2100])


def test_darkfield_colonies_bright() -> None:
    scene, t = generate_scene(PlateSpec(n_colonies=40, seed=1, mode="DF", vignetting=0))
    centres = scene[t.colonies[:, 1].round().astype(int), t.colonies[:, 0].round().astype(int)]
    background = np.median(scene[1400:1600, 1900:2100])
    assert np.all(centres > 3 * background)


def test_marks_drawn_at_truth_positions() -> None:
    scene, t = generate_scene(PlateSpec(n_colonies=0, vignetting=0))
    for x, y in t.fiducials_px:
        assert scene[round(y), round(x)] < 0.1  # dark dot on grey stage
    (x0, y0), (x1, y1) = t.scale_bar_px
    assert scene[round((y0 + y1) / 2), round(x0)] < 0.1
    assert abs(math.dist((x0, y0), (x1, y1)) * t.um_per_px / 1000 - 30.0) < 1e-9
    zx, zy = t.zero_mark_px
    assert scene[round(zy), round(zx)] < 0.1


def test_affine_moves_everything() -> None:
    shift = ((1.0, 0.0, 12.0), (0.0, 1.0, -7.0))
    a = generate_scene(PlateSpec(n_colonies=5, seed=2))[1]
    b = generate_scene(PlateSpec(n_colonies=5, seed=2, affine=shift))[1]
    assert np.allclose(b.fiducials_px - a.fiducials_px, [12.0, -7.0])
    assert np.allclose(b.colonies[:, :2] - a.colonies[:, :2], [12.0, -7.0])


def test_blur_reduces_detail() -> None:
    def sharpness(sigma: float) -> float:
        spec = PlateSpec(n_colonies=100, seed=1, noise=False, vignetting=0, blur_sigma_px=sigma)
        img = generate(spec).image.astype(float)
        return float((np.diff(img, axis=1) ** 2).mean())

    assert sharpness(3.0) < 0.5 * sharpness(0.0)


def test_vignetting_darkens_corners() -> None:
    flat, _ = generate_scene(
        PlateSpec(n_colonies=0, draw_plate=False, draw_marks=False, vignetting=0)
    )
    vig, _ = generate_scene(
        PlateSpec(n_colonies=0, draw_plate=False, draw_marks=False, vignetting=0.2)
    )
    assert np.allclose(flat, flat[0, 0])
    assert vig[0, 0] == pytest.approx(0.8 * flat[0, 0], rel=1e-3)
    assert vig[1517, 2011] == pytest.approx(flat[1517, 2011], rel=1e-3)


def test_impossible_density_raises() -> None:
    with pytest.raises(ValueError, match="cannot place"):
        place_colonies(PlateSpec(n_colonies=5000, colony_diameter_mm=2.0), np.random.default_rng(0))


def test_kwargs_and_spec_are_exclusive() -> None:
    with pytest.raises(TypeError):
        generate(PlateSpec(), n_colonies=3)

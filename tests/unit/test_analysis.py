"""Build plan 4.1 to 4.7: analysis v1 on synthetic backlight spread plates."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial import cKDTree

from colcount.analysis.mask import NoPlateError, find_plate
from colcount.analysis.params import AnalysisParams
from colcount.analysis.pipeline import AnalysisResult, analyze, render_overlay
from colcount.analysis.preprocess import polarity_for, preprocess
from colcount.analysis.qc import QcInputs, is_unusable, qc_flags
from colcount.analysis.segment import segment
from colcount.calibration.calibrate import calibrate_from_image
from tests.data.synth import MODE_LEVELS, PlateSpec, expose, generate, generate_scene

UM = 33.0


@pytest.fixture(scope="module")
def plate100() -> tuple[np.ndarray, object]:
    s = generate(PlateSpec(n_colonies=100, seed=21))
    return s.image, s.truth


# ------------------------------------------------------------- 4.1 plate mask
@pytest.mark.parametrize(
    "spec",
    [
        PlateSpec(n_colonies=50, seed=1),
        PlateSpec(n_colonies=50, seed=2, plate_offset_mm=(2.0, -1.5)),
        PlateSpec(n_colonies=50, seed=3, mode="DF"),
        PlateSpec(n_colonies=300, seed=4, colony_diameter_mm=0.6),
    ],
    ids=["centred", "offset-in-pocket", "darkfield", "crowded"],
)
def test_rim_radius_within_2px(spec: PlateSpec) -> None:
    s = generate(spec)
    p = find_plate(s.image, UM, rim="dark" if spec.mode == "BL" else "bright")
    assert p.radius_px == pytest.approx(s.truth.plate_radius_px, abs=2)
    assert np.hypot(*np.subtract(p.center, s.truth.plate_center_px)) < 2


def test_mask_excludes_rim_band(plate100: tuple) -> None:
    img, truth = plate100
    p = find_plate(img, UM)
    mask = p.mask(img.shape)
    cx, cy = truth.plate_center_px
    band_px = (1.0 + AnalysisParams().rim_band_mm) * 1000 / UM
    r_in = truth.plate_radius_px - band_px
    assert mask[round(cy), round(cx)]
    assert mask[round(cy), round(cx + r_in - 3)]
    assert not mask[round(cy), round(cx + r_in + 3)]
    assert not mask[round(cy), round(cx + truth.plate_radius_px - 10)]


def test_no_plate_raises() -> None:
    s = generate(PlateSpec(n_colonies=0, draw_plate=False))
    with pytest.raises(NoPlateError):
        find_plate(s.image, UM)


# ---------------------------------------------------------- 4.2 preprocessing
def test_background_residual_below_2_percent() -> None:
    s = generate(PlateSpec(n_colonies=0, seed=5, vignetting=0.25))
    p = find_plate(s.image, UM)
    mask = p.mask(s.image.shape)
    pre = preprocess(s.image, mask, "dark", UM)
    from scipy import ndimage

    smooth = ndimage.uniform_filter(pre.signal, 32)
    assert np.abs(smooth[ndimage.binary_erosion(mask, iterations=40)]).max() < 0.02


def test_polarity_rules() -> None:
    assert polarity_for("BL") == "dark"
    assert polarity_for("DF") == "bright"
    assert polarity_for("TOP RG") == "bright"
    assert polarity_for("BL", "PFU") == "bright"


def test_pfu_plaques_become_positive_signal() -> None:
    # Plaques: clear (brighter) holes in a turbid lawn, in backlight.
    lawn = replace(MODE_LEVELS["BL"], agar=0.35, colony_contrast=0.8, colonies_bright=True)
    s = generate(PlateSpec(n_colonies=40, seed=6, levels=lawn))
    p = find_plate(s.image, UM)
    mask = p.mask(s.image.shape)
    pre = preprocess(s.image, mask, polarity_for("BL", "PFU"), UM)
    xs, ys = s.truth.colonies[:, 0].round().astype(int), s.truth.colonies[:, 1].round().astype(int)
    assert np.all(pre.signal[ys, xs] > 0.3)
    wrong = preprocess(s.image, mask, "dark", UM)
    assert np.all(wrong.signal[ys, xs] < 0.05)
    assert analyze(s.image, mode="BL", count_type="PFU").count == 40


# ------------------------------------------------------------- 4.3 segmentation
@pytest.mark.parametrize(("seed", "diameter"), [(31, 1.0), (32, 0.5), (33, 2.0), (34, 0.4)])
def test_100_separated_colonies_exact(seed: int, diameter: float) -> None:
    spec = PlateSpec(
        n_colonies=100, colony_diameter_mm=diameter, diameter_cv=0.1, seed=seed, min_gap_mm=0.5
    )
    s = generate(spec)
    assert analyze(s.image).count == 100


def test_min_size_drops_specks() -> None:
    s = generate(PlateSpec(n_colonies=50, colony_diameter_mm=0.15, diameter_cv=0, seed=35))
    assert analyze(s.image).count == 0  # below the 0.3 mm minimum
    assert analyze(s.image, params=AnalysisParams(min_colony_diameter_mm=0.1)).count == 50


# ------------------------------------------------------------------ 4.4 splitting
@pytest.mark.parametrize("sizes", [(2,), (3,)], ids=["pairs", "triplets"])
def test_touching_groups_are_split(sizes: tuple[int, ...]) -> None:
    s = generate(
        PlateSpec(
            n_colonies=60, touching_fraction=1.0, cluster_sizes=sizes, seed=41, diameter_cv=0.1
        )
    )
    r = analyze(s.image)
    assert r.count == pytest.approx(60, abs=2)
    assert r.merged_fraction > 0.5


@pytest.mark.parametrize("seed", [51, 52, 53])
def test_200_with_20_percent_touching_within_3_percent(seed: int) -> None:
    s = generate(PlateSpec(n_colonies=200, touching_fraction=0.2, seed=seed))
    assert analyze(s.image).count == pytest.approx(200, rel=0.03)


# ---------------------------------------------------------------- 4.5 measurement
def test_diameters_match_truth_within_1px() -> None:
    s = generate(PlateSpec(n_colonies=80, seed=61, diameter_cv=0.3, min_gap_mm=0.5))
    r = analyze(s.image)
    tree = cKDTree(s.truth.colonies[:, :2])
    dist, idx = tree.query([[c.x, c.y] for c in r.colonies])
    assert dist.max() < 1.0
    true_d = 2 * s.truth.colonies[idx, 2]
    measured = np.array([c.diameter_px for c in r.colonies])
    assert np.abs(measured - true_d).max() < 1.0
    assert all(0.85 < c.circularity <= 1.0 for c in r.colonies)
    assert all(abs(c.diameter_mm - c.diameter_px * UM / 1000) < 1e-9 for c in r.colonies)


# ---------------------------------------------------------------------- 4.6 flags
@pytest.fixture(scope="module")
def calibration(plate100: tuple):  # type: ignore[no-untyped-def]
    return calibrate_from_image(plate100[0], "sim")


def test_clean_plate_has_no_flags(plate100: tuple, calibration) -> None:  # type: ignore[no-untyped-def]
    r = analyze(plate100[0], calibration=calibration)
    assert r.flags == []
    assert r.count == 100


def test_flag_tntc() -> None:
    s = generate(PlateSpec(n_colonies=120, seed=71))
    assert "tntc" in analyze(s.image, params=AnalysisParams(tntc_count=100)).flags
    assert "tntc" in analyze(s.image, params=AnalysisParams(tntc_coverage=0.005)).flags


def test_flag_merged() -> None:
    s = generate(PlateSpec(n_colonies=100, touching_fraction=0.6, seed=72))
    assert "merged" in analyze(s.image).flags


def test_flag_focus(calibration) -> None:  # type: ignore[no-untyped-def]
    s = generate(PlateSpec(n_colonies=100, seed=73, blur_sigma_px=3.0))
    r = analyze(s.image, calibration=calibration)
    assert "focus" in r.flags and r.unusable


def test_flag_exposure_saturated_and_dark() -> None:
    scene, _ = generate_scene(PlateSpec(n_colonies=50, seed=74))
    rng = np.random.default_rng(0)
    over = analyze(expose(scene, 2.5, rng))
    assert "exposure" in over.flags and over.unusable
    under = analyze(expose(scene, 0.05, rng))
    assert "exposure" in under.flags


def test_flag_no_plate() -> None:
    s = generate(PlateSpec(n_colonies=0, draw_plate=False, seed=75))
    r = analyze(s.image)
    assert r.flags == ["no_plate"] and r.count == 0 and r.unusable and r.error


def test_flag_drift(calibration) -> None:  # type: ignore[no-untyped-def]
    s = generate(PlateSpec(n_colonies=100, seed=76, affine=((1, 0, 9.0), (0, 1, 0))))
    r = analyze(s.image, calibration=calibration)
    assert r.flags == ["drift"] and not r.unusable
    assert r.count == 100


def test_qc_flag_order_and_unusable() -> None:
    q = QcInputs(2000, 0.6, 0.5, 0.2, 0.5, 0.1, ["x"])
    assert qc_flags(q) == ["exposure", "focus", "drift", "tntc", "merged"]
    assert is_unusable(["focus"]) and not is_unusable(["tntc", "merged", "drift"])


# ---------------------------------------------------------------- 4.7 pipeline
def test_result_serialises(plate100: tuple) -> None:
    r = analyze(plate100[0])
    text = r.to_json()
    back = AnalysisResult.from_dict(json.loads(text))
    assert back.to_dict() == r.to_dict()
    assert back.count == 100 and len(back.colonies) == 100


def test_same_input_same_hash_and_count(plate100: tuple) -> None:
    a, b = analyze(plate100[0]), analyze(plate100[0].copy())
    assert a.params_hash == b.params_hash == AnalysisParams().hash()
    assert a.count == b.count
    assert [c.to_dict() for c in a.colonies] == [c.to_dict() for c in b.colonies]
    assert AnalysisParams(rim_band_mm=2.0).hash() != a.params_hash


def test_overlay_png_written(tmp_path: Path, plate100: tuple) -> None:
    r = analyze(plate100[0])
    out = render_overlay(plate100[0], r, tmp_path / "overlay" / "a.png")
    assert out.exists() and out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    with Image.open(out) as im:
        assert im.size == (1006, 759)


def test_segment_on_empty_signal() -> None:
    sig = np.zeros((50, 50), np.float32)
    seg = segment(sig, np.ones((50, 50), bool), 0.01, UM)
    assert seg.count == 0 and seg.merged_fraction == 0


# ------------------------------------------------- 7.4 darkfield and top light
@pytest.mark.parametrize("mode", ["DF", "TOP"])
@pytest.mark.parametrize("n", [40, 150, 300])
def test_darkfield_and_top_light_counts(mode: str, n: int) -> None:
    s = generate(PlateSpec(n_colonies=n, seed=n, mode=mode))  # type: ignore[arg-type]
    r = analyze(s.image, mode)
    assert abs(r.count - n) <= max(1, round(0.01 * n)) and not r.unusable


@pytest.mark.parametrize("mode", ["DF", "TOP"])
def test_darkfield_and_top_light_touching(mode: str) -> None:
    s = generate(PlateSpec(n_colonies=200, touching_fraction=0.2, seed=11, mode=mode))  # type: ignore[arg-type]
    r = analyze(s.image, mode)
    assert abs(r.count - 200) <= 6

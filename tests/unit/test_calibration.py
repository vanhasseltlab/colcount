"""Build plan 3.1 to 3.6: calibration functions on synthetic images."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from colcount.calibration.calibrate import calibrate_from_image
from colcount.calibration.drift import DriftLimits, drift_check, measure_image
from colcount.calibration.fiducials import CalibrationError, find_fiducials
from colcount.calibration.flatfield import apply_flat_field, average_frames, flat_field
from colcount.calibration.focus import FOCUS_SCORE_VERSION, focus_score, scale_bar_roi
from colcount.calibration.geometry import FIDUCIALS_MM, nominal_px
from colcount.calibration.record import CalibrationRecord
from colcount.calibration.scale import measure_scale_bar
from colcount.calibration.tilt import levelling_indicators, tilt_from_fiducials
from tests.data.synth import PlateSpec, expose, generate, generate_scene

BASE = PlateSpec(n_colonies=60, seed=11)


@pytest.fixture(scope="module")
def clean() -> np.ndarray:
    return generate(BASE).image


# ------------------------------------------------------------- 3.1 fiducials
@pytest.mark.parametrize(
    "spec",
    [
        BASE,
        replace(BASE, affine=((1.0, 0.0, 3.37), (0.0, 1.0, -2.61))),
        replace(
            BASE, affine=((math.cos(0.01), -math.sin(0.01), 0), (math.sin(0.01), math.cos(0.01), 0))
        ),
        replace(BASE, mode="DF"),
        replace(BASE, um_per_px=33.6),
    ],
    ids=["nominal", "shifted", "rotated", "darkfield", "scale"],
)
def test_fiducials_subpixel(spec: PlateSpec) -> None:
    s = generate(spec)
    found = find_fiducials(s.image, spec.um_per_px)
    assert np.abs(found - s.truth.fiducials_px).max() < 0.3


def test_fiducials_robust_to_colony_near_a_dot() -> None:
    # A colony-sized dark speck 3 mm from the first dot, and a smaller one 2 mm away.
    fx, fy = FIDUCIALS_MM[0]
    spec = replace(BASE, specks_mm=((fx + 3.0, fy, 1.8), (fx, fy + 2.0, 1.0)))
    s = generate(spec)
    found = find_fiducials(s.image)
    assert np.abs(found - s.truth.fiducials_px).max() < 0.3


def test_missing_fiducials_raise() -> None:
    s = generate(replace(BASE, draw_marks=False))
    with pytest.raises(CalibrationError):
        find_fiducials(s.image)


# ------------------------------------------------------------- 3.2 scale bar
@pytest.mark.parametrize("um", [33.0, 32.5, 34.0])
def test_scale_bar(um: float) -> None:
    s = generate(replace(BASE, um_per_px=um))
    m = measure_scale_bar(s.image, find_fiducials(s.image, um))
    assert m.um_per_px == pytest.approx(um, abs=0.1)
    (x0, y0), (x1, y1) = s.truth.scale_bar_px
    assert np.allclose(m.ends_px, [[x0, y0], [x1, y1]], atol=1.0)


def test_scale_bar_example_from_plan(clean: np.ndarray) -> None:
    m = measure_scale_bar(clean, find_fiducials(clean))
    assert 32.9 <= m.um_per_px <= 33.1


# ----------------------------------------------------------------- 3.3 focus
def test_focus_score_decreases_with_blur() -> None:
    scores = []
    for sigma in (0, 1, 2, 4):
        s = generate(replace(BASE, blur_sigma_px=sigma))
        fid = find_fiducials(s.image)
        scores.append(focus_score(s.image, scale_bar_roi(fid, s.image.shape)))
    assert scores == sorted(scores, reverse=True)
    assert len(set(scores)) == 4


def test_focus_score_whole_image_and_small_roi() -> None:
    img = np.zeros((20, 20), np.uint16)
    img[5:15, 5:15] = 1000
    assert focus_score(img) > 0
    with pytest.raises(ValueError):
        focus_score(img, (slice(0, 2), slice(0, 2)))


# ------------------------------------------------------------------ 3.4 tilt
@pytest.mark.parametrize(("tx", "ty"), [(0.0, 0.0), (2.0, 0.0), (0.0, 1.5), (1.0, 3.0), (5.0, 0.5)])
def test_affine_tilt_recovered(tx: float, ty: float) -> None:
    cx = math.cos(math.radians(tx))
    cy = math.cos(math.radians(ty))
    rot = math.radians(0.3)
    a = np.array([[math.cos(rot), -math.sin(rot)], [math.sin(rot), math.cos(rot)]]) @ np.diag(
        [cx, cy]
    )
    spec = replace(BASE, n_colonies=10, affine=((a[0, 0], a[0, 1], 4.0), (a[1, 0], a[1, 1], -3.0)))
    s = generate(spec)
    reference = nominal_px(FIDUCIALS_MM)
    t = tilt_from_fiducials(find_fiducials(s.image, expected_px=s.truth.fiducials_px), reference)
    assert t.tilt_x_deg == pytest.approx(tx, abs=0.1)
    assert t.tilt_y_deg == pytest.approx(ty, abs=0.1)
    assert t.rotation_deg == pytest.approx(0.3, abs=0.05)


def test_tilt_ignores_height_change() -> None:
    reference = nominal_px(FIDUCIALS_MM)
    for factor in (0.98, 1.02):
        t = tilt_from_fiducials(reference * factor - 40, reference, absolute=False)
        assert t.tilt_x_deg == pytest.approx(0, abs=1e-3)
        assert t.tilt_y_deg == pytest.approx(0, abs=1e-3)
        assert t.scale == pytest.approx(factor)


def test_relative_tilt_sees_axis_difference() -> None:
    reference = nominal_px(FIDUCIALS_MM)
    squeezed = (reference - 2011.5) * [math.cos(math.radians(2)), 1.0] * 0.99 + 2011.5
    t = tilt_from_fiducials(squeezed, reference, absolute=False)
    assert t.tilt_x_deg == pytest.approx(2.0, abs=0.01)
    assert t.tilt_y_deg == pytest.approx(0.0, abs=0.01)


def test_levelling_indicators() -> None:
    reference = nominal_px(FIDUCIALS_MM)
    assert levelling_indicators(tilt_from_fiducials(reference, reference)).all_ok
    squeezed = reference.copy()
    squeezed[:, 0] = (squeezed[:, 0] - 2011.5) * math.cos(math.radians(1)) + 2011.5
    ind = levelling_indicators(tilt_from_fiducials(squeezed, reference))
    assert (ind.tilt_x, ind.tilt_y, ind.rotation) == ("adjust", "ok", "ok")


# ------------------------------------------------------------ 3.5 flat field
def test_flat_field_removes_vignetting() -> None:
    rng = np.random.default_rng(3)
    flat_spec = PlateSpec(n_colonies=0, draw_plate=False, draw_marks=False, vignetting=0.25)
    scene, _ = generate_scene(flat_spec)
    dark = [expose(np.zeros_like(scene), 1.0, rng, dark_level=20) for _ in range(4)]
    bright = [expose(scene, 1.0, rng, dark_level=20) for _ in range(4)]
    dark_avg, bright_avg = average_frames(dark), average_frames(bright)
    gain = flat_field(dark_avg, bright_avg)

    test = expose(scene, 1.0, rng, dark_level=20)  # a new frame of the same vignetted field
    raw = test.astype(np.float32) - 20
    corrected = apply_flat_field(test, dark_avg, gain)
    # Large-scale residual (smoothed, so pixel noise does not count).
    from scipy import ndimage

    def residual(a: np.ndarray) -> float:
        sm = ndimage.uniform_filter(a, 64)[64:-64, 64:-64]
        return float((sm.max() - sm.min()) / sm.mean())

    assert residual(raw) > 0.2
    assert residual(corrected) < 0.02


def test_flat_field_rejects_bad_reference() -> None:
    z = np.zeros((10, 10), np.uint16)
    with pytest.raises(ValueError):
        flat_field(z + 100, z)
    with pytest.raises(ValueError):
        flat_field(z, np.zeros((5, 5), np.uint16))


# ------------------------------------------------------------------ 3.6 drift
@pytest.fixture(scope="module")
def calibration(clean: np.ndarray):  # type: ignore[no-untyped-def]
    return calibrate_from_image(clean, "revC-sim")


def test_calibration_from_clean_image(calibration, clean: np.ndarray) -> None:  # type: ignore[no-untyped-def]
    assert calibration.um_per_px == pytest.approx(33.0, abs=0.1)
    assert calibration.focus_reference > 0
    assert drift_check(clean, calibration) == []


def test_clean_new_plate_gives_no_warning(calibration) -> None:  # type: ignore[no-untyped-def]
    other = generate(replace(BASE, n_colonies=200, seed=99)).image
    assert drift_check(other, calibration) == []


@pytest.mark.parametrize(
    ("change", "kinds"),
    [
        ({"affine": ((1.0, 0.0, 8.0), (0.0, 1.0, 0.0))}, {"fiducials_moved"}),
        ({"blur_sigma_px": 3.0}, {"focus"}),
        ({"um_per_px": 33.0 / 1.02}, {"scale", "fiducials_moved"}),
        ({"draw_marks": False}, {"fiducials_missing"}),
    ],
    ids=["shifted", "blurred", "camera-lower", "marks-hidden"],
)
def test_drift_triggers_the_right_warning(calibration, change: dict, kinds: set[str]) -> None:  # type: ignore[no-untyped-def]
    img = generate(replace(BASE, seed=5, **change)).image
    warnings = drift_check(img, calibration)
    assert {w.kind for w in warnings} == kinds


def test_small_shift_within_limits(calibration) -> None:  # type: ignore[no-untyped-def]
    img = generate(replace(BASE, seed=6, affine=((1.0, 0.0, 2.0), (0.0, 1.0, -2.0)))).image
    assert drift_check(img, calibration, DriftLimits()) == []
    assert measure_image(img, calibration).um_per_px == pytest.approx(33.0, abs=0.1)


def test_old_focus_reference_is_not_compared() -> None:
    """The focus score changed scale: a record from before it must be ignored."""
    old = CalibrationRecord.from_dict(
        {
            "schema": "colcount.calibration",
            "device_id": "cam1",
            "um_per_px": 50.0,
            "fiducials_px": [[1.0, 2.0]],
            "focus_reference": 1234.5,
            "created": "2026-01-01T00:00:00+00:00",
        }
    )
    assert old.focus_version == 1 and old.focus_reference == 1234.5
    assert old.comparable_focus is None
    fresh = CalibrationRecord("cam1", 50.0, ((1.0, 2.0),), focus_reference=9.0)
    assert fresh.focus_version == FOCUS_SCORE_VERSION
    assert fresh.comparable_focus == 9.0
    assert CalibrationRecord.from_dict(fresh.to_dict()).comparable_focus == 9.0

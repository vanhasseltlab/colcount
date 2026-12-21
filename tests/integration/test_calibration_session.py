"""Build plan 3.8 (Sim): calibration screen logic with the simulators."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from colcount.app.calibration_session import capture_flat_field, check_image, save_calibration
from colcount.calibration.flatfield import apply_flat_field
from colcount.data.store import DataStore
from colcount.devices import synth
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController


def test_check_level_box_passes() -> None:
    img = synth.generate(synth.PlateSpec(n_colonies=20, seed=1)).image
    c = check_image(img)
    assert c.ok, c.messages
    assert c.scale_bar_mm is not None and abs(c.scale_bar_mm - 30.0) < 0.3
    assert c.indicators is not None and c.indicators.all_ok
    assert len(c.fiducials_px) == 3


def test_check_tilted_and_missing_marks() -> None:
    tilted = synth.generate(
        synth.PlateSpec(n_colonies=20, seed=2, affine=((0.995, 0.0, 0.0), (0.0, 1.0, 0.0)))
    ).image
    c = check_image(tilted)
    assert not c.ok and any("levelling" in m for m in c.messages)
    blank = synth.generate(synth.PlateSpec(n_colonies=0, draw_marks=False, seed=3)).image
    c = check_image(blank)
    assert not c.ok and c.messages[0].startswith("marks not found")


def test_flat_field_and_save(tmp_data_root: Path) -> None:
    ctrl = SimController(flip_time_scale=0.0)
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False,
                    plate=synth.PlateSpec(n_colonies=0, draw_plate=False))  # fmt: skip
    ctrl.open()
    cam.open()
    store = DataStore(tmp_data_root)
    try:
        ff = capture_flat_field(store, cam, ctrl, {"BL": 5000.0}, stamp="t1", frames=2, settle_s=0)
        assert set(ff["BL"]) == {"dark", "gain"}
        assert ctrl.light_mode == "OFF"
        img = synth.generate(synth.PlateSpec(n_colonies=5, seed=4)).image
        rec = save_calibration(store, img, "box", flat_fields=ff)
        assert store.latest_calibration("box") is not None
        assert rec.flat_fields["BL"] == ff["BL"]
        again = save_calibration(store, img, "box")  # flat field carried over
        assert again.flat_fields == rec.flat_fields
        loaded = store.load_flat_field(rec, "BL")
        assert loaded is not None
        dark, gain = loaded
        ctrl.set_mode("BL")
        bright = cam.grab()
        assert bright.mean() > 100  # light on
        flat = apply_flat_field(bright, dark, gain)
        assert flat.std() < bright.std()
        assert store.events("calibration")
    finally:
        store.close()
        ctrl.close()


def test_focus_drop_reported() -> None:
    sharp = synth.generate(synth.PlateSpec(n_colonies=20, seed=5)).image
    blurred = synth.generate(synth.PlateSpec(n_colonies=20, seed=5, blur_sigma_px=3.0)).image
    from colcount.calibration.calibrate import calibrate_from_image

    ref = calibrate_from_image(sharp, "box")
    c = check_image(blurred, ref)
    assert c.focus_ratio is not None and c.focus_ratio < 0.7
    assert any("focus" in m for m in c.messages)
    assert check_image(sharp, replace(ref)).ok

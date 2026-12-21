"""Build plan 7.2, 7.3, 7.5 (Sim): multi-mode capture, preview, profile changes."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from colcount.acquisition.capture import CaptureSequence
from colcount.acquisition.profile import DEFAULT_PROFILES, ImagingProfile, ModeSetting
from colcount.app.calibration_session import capture_flat_field, save_calibration
from colcount.app.preview import PreviewModel
from colcount.app.run_controller import RunState
from colcount.app.run_session import RunSession
from colcount.data.imageio import read_sidecar, sidecar_path
from colcount.data.plate_table import ConditionSet, DrugSpec, build_plate_table
from colcount.data.store import DataStore, ExperimentMeta
from colcount.devices import synth
from colcount.devices.manager import Devices
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController

OPAQUE = DEFAULT_PROFILES["opaque agar"]
THREE = ImagingProfile("all three", (ModeSetting("TOP", 20000.0), ModeSetting("DF", 20000.0, 6.0),
                                     ModeSetting("BL", 5000.0)))  # fmt: skip


@pytest.fixture
def devices() -> Iterator[Devices]:
    ctrl = SimController(flip_time_scale=0.0)
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False,
                    plate=synth.PlateSpec(n_colonies=60, seed=1))  # fmt: skip
    ctrl.open()
    cam.open()
    d = Devices(cam, ctrl, True, True)
    yield d
    d.close()


def test_capture_order_flip_and_lights_off(devices: Devices) -> None:
    ctrl = devices.controller
    assert isinstance(ctrl, SimController)
    ctrl.sent.clear()
    res = CaptureSequence(devices.camera, ctrl, led_settle_s=0).run(THREE)
    assert [f.setting.mode for f in res.frames] == ["BL", "DF", "TOP"]
    modes = [c for c in ctrl.sent if c.startswith("MODE")]
    assert modes == ["MODE BL", "MODE DF", "MODE TOP W", "MODE OFF"]
    assert ctrl.light_mode == "OFF"
    assert set(res.timings) == {"BL_mode_s", "BL_grab_s", "DF_mode_s", "DF_grab_s",
                                "TOP W_mode_s", "TOP W_grab_s"}  # fmt: skip
    # Each mode really is a different image.
    means = [float(f.image.mean()) for f in res.frames]
    assert len({round(m) for m in means}) == 3


def test_flip_timing_realistic() -> None:
    ctrl = SimController(flip_time_scale=1.0)
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False)
    ctrl.open()
    cam.open()
    try:
        cam.grab()
        res = CaptureSequence(cam, ctrl).run(OPAQUE)  # DF and TOP need the black side up
        assert res.timings["DF_mode_s"] >= 0.7  # the flip happens before darkfield
        assert res.timings["TOP W_mode_s"] < 0.5  # no second flip
    finally:
        ctrl.close()


def test_multimode_run_files_and_flat_field(devices: Devices, tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        cam = devices.camera
        assert isinstance(cam, SimCamera)
        cam.set_plate(synth.PlateSpec(n_colonies=0, draw_plate=False))  # blank for the flat field
        ff = capture_flat_field(store, devices.camera, devices.controller,
                                {"DF": 20000.0, "TOP": 20000.0}, stamp="ff", frames=1,
                                settle_s=0)  # fmt: skip
        cam.set_plate(synth.PlateSpec(n_colonies=60, seed=1))
        cal = save_calibration(store, synth.generate(synth.PlateSpec(n_colonies=0)).image, "sim",
                               flat_fields=ff)  # fmt: skip
        rows = build_plate_table(ConditionSet([DrugSpec("COL", [0, 1])], [0], [3]))
        exp = store.create_experiment(ExperimentMeta("P", "OPQ", "Ana"), rows, OPAQUE.to_dict())
        s = RunSession(store, devices, exp, OPAQUE, "Ana", settle_s=0.01, led_settle_s=0.0,
                       calibration=cal)  # fmt: skip
        assert s.flat_field_paths("DF") is not None and s.flat_field_paths("BL") is None
        s.start()
        try:
            s.capture_now()
            assert s.wait_idle(60, until=lambda: s.rc.snap.seq == 2), (s.rc.snap, s.drain().errors)
            # 7.5: switch profile mid-experiment, logged, used for the next plate.
            s.change_profile(DEFAULT_PROFILES["clear agar"])
            assert s.wait_idle(until=lambda: s.rc.profile.name == "clear agar")
            s.capture_now()
            assert s.wait_idle(60, until=lambda: s.rc.state == RunState.DONE), s.rc.snap
        finally:
            s.stop()
        folder = tmp_data_root / "Ana" / "P" / "OPQ"
        names = sorted(p.name for p in folder.glob("*.tiff"))
        assert names == ["P_OPQ_COL_C0_T0_D3_R1.tiff", "P_OPQ_COL_C0_T0_D3_R1_top.tiff",
                         "P_OPQ_COL_C1_T0_D3_R1.tiff"]  # fmt: skip
        first = read_sidecar(sidecar_path(folder / names[0]))
        assert first["image"]["mode"] == "DF" and first["image"]["primary"]
        assert first["profile"]["name"] == "opaque agar"
        last = read_sidecar(sidecar_path(folder / names[2]))
        assert last["profile"]["name"] == "clear agar" and last["image"]["mode"] == "BL"
        ev = store.events("profile_change")
        assert len(ev) == 1 and ev[0].details["old"]["name"] == "opaque agar"
        text = store.export_csv(exp).read_text("utf-8")
        assert "# imaging_profile: name=clear agar; modes=mode=BL" in text
        doc = json.loads((folder / "experiment.json").read_text("utf-8"))
        assert doc["imaging_profile"]["name"] == "clear agar"
        rows_out = store.export_rows(exp)
        assert [r.auto_count for r in rows_out] == [60, 60]
    finally:
        store.close()


def test_profile_snapshots_never_change(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        rows = build_plate_table(ConditionSet([DrugSpec("COL", [0])], [0], [3]))
        a = ImagingProfile("mine", (ModeSetting("BL", 5000.0),))
        b = ImagingProfile("mine", (ModeSetting("BL", 2000.0),))
        e1 = store.create_experiment(ExperimentMeta("P", "A", "Ana"), rows, a.to_dict())
        e2 = store.create_experiment(ExperimentMeta("P", "B", "Ana"), rows, b.to_dict())
        e3 = store.create_experiment(ExperimentMeta("P", "C", "Ana"), rows, b.to_dict())
        h = [store.export_header(e).profile for e in (e1, e2, e3)]
        assert h[0] == a.to_dict() and h[1] == b.to_dict() == h[2]
        store.change_profile(e1, a.to_dict(), "Ana")  # same profile: no event
        assert store.events("profile_change") == []
    finally:
        store.close()


def test_preview_model(devices: Devices) -> None:
    m = PreviewModel(devices.camera, devices.controller, led_settle_s=0)
    frames = m.capture_all()
    assert list(frames) == ["BL", "DF", "TOP"]
    assert all(f.result.count == 60 for f in frames.values())
    assert all(f.exposure_hint == "exposure ok" for f in frames.values())
    m.set("BL", exposure_us=200000.0)
    over = m.capture_all(["BL"])["BL"]
    assert over.exposure_hint.startswith("over-exposed") and over.result.unusable
    m.set("BL", exposure_us=4000.0)
    m.set("TOP", colours="R", gain_db=3)
    m.enabled = {"TOP", "BL"}
    p = m.profile(" mine ")
    assert p.name == "mine" and [s.mode for s in p.modes] == ["BL", "TOP"]
    assert p.modes[1].colours == "R" and p.modes[1].gain_db == 3.0
    again = PreviewModel.from_profile(p, devices.camera, devices.controller)
    assert again.enabled == {"BL", "TOP"} and again.settings["TOP"].colours == "R"
    m.enabled = set()
    with pytest.raises(ValueError):
        m.profile("x")
    with pytest.raises(ValueError):
        m.capture_all()

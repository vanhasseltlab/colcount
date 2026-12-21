"""Build plan 5.6 (Sim): a run driven like the Run screen does, with the simulators."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from colcount.acquisition.profile import DEFAULT_PROFILES
from colcount.app.edit_model import EditModel
from colcount.app.live import LiveFeed
from colcount.app.run_controller import RunState
from colcount.app.run_session import RunSession
from colcount.app.worker import AnalysisWorker
from colcount.data.plate_table import ConditionSet, DrugSpec, build_plate_table
from colcount.data.store import DataStore, ExperimentMeta
from colcount.devices import synth
from colcount.devices.manager import Devices
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController

S = RunState


@pytest.fixture
def rig(tmp_data_root: Path) -> Iterator[tuple[DataStore, Devices, int]]:
    ctrl = SimController(flip_time_scale=0.0)
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False)
    ctrl.open()
    cam.open()
    devices = Devices(cam, ctrl, True, True)
    store = DataStore(tmp_data_root)
    rows = build_plate_table(ConditionSet([DrugSpec("COL", [0, 1, 2])], [0], [3]))
    exp = store.create_experiment(ExperimentMeta("P", "E", "Ana"), rows)
    yield store, devices, exp
    devices.close()
    store.close()


def put_plate(devices: Devices, plate: synth.PlateSpec) -> None:
    assert isinstance(devices.camera, SimCamera) and isinstance(devices.controller, SimController)
    devices.camera.set_plate(plate)
    devices.controller.set_drawer(False)
    devices.controller.set_drawer(True)


def session(store: DataStore, devices: Devices, exp: int, **kw) -> RunSession:  # type: ignore[no-untyped-def]
    s = RunSession(store, devices, exp, DEFAULT_PROFILES["clear agar"], "Ana",
                   settle_s=0.01, led_settle_s=0.0, **kw)  # fmt: skip
    s.start()
    return s


def test_inline_run_with_blocked_plate_and_live_view(rig) -> None:  # type: ignore[no-untyped-def]
    store, devices, exp = rig
    live = LiveFeed(devices.camera)
    live.start()
    s = session(store, devices, exp, live=live)
    try:
        assert s.wait_idle(60, until=lambda: s.rc.state == S.READY)
        put_plate(devices, synth.PlateSpec(n_colonies=60, seed=1))
        assert s.wait_idle(60, until=lambda: s.rc.snap.seq == 2)
        put_plate(devices, synth.PlateSpec(n_colonies=0, draw_plate=False, seed=2))
        assert s.wait_idle(60, until=lambda: s.rc.state == S.BLOCKED)
        s.skip("no plate")
        assert s.wait_idle(60, until=lambda: s.rc.snap.seq == 3)
        s.capture_now()  # manual trigger, same synthetic scene as before: still no plate
        assert s.wait_idle(60, until=lambda: s.rc.state == S.BLOCKED)
        devices.camera.set_plate(synth.PlateSpec(n_colonies=40, seed=3))  # type: ignore[attr-defined]
        s.retake()
        assert s.wait_idle(60, until=lambda: s.rc.state == S.DONE)
        up = s.drain()
        assert up.drawer == ["CLOSED", "OPEN", "CLOSED"]  # the drawer starts open
        assert len(up.results) == 4 and not up.errors
        # Every change is pushed to the screen. READY is left out: the run is
        # already in it when the session starts, so there is no change to see.
        states = {snap.state for snap in up.snapshots}
        assert states >= {S.CAPTURING, S.BLOCKED, S.DONE}
        assert up.snapshots[-1].state == S.DONE
        assert live.running and live.latest()[1] is not None
    finally:
        s.stop()
        live.stop()
    rows = store.export_rows(exp)
    assert [r.status for r in rows] == ["imaged", "skipped", "imaged"]
    assert rows[0].auto_count == 60 and rows[2].auto_count == 40


def test_review_every_plate_with_correction(rig) -> None:  # type: ignore[no-untyped-def]
    store, devices, exp = rig
    s = session(store, devices, exp, review_every_plate=True)
    try:
        put_plate(devices, synth.PlateSpec(n_colonies=30, seed=5))
        assert s.wait_idle(60, until=lambda: s.rc.state == S.SHOW_RESULT)
        (_path, result), *_ = s.drain().results
        m = EditModel.from_colonies([(c.x, c.y, c.diameter_px) for c in result.colonies])
        m.click(result.colonies[0].x, result.colonies[0].y)
        s.accept(m.correction())
        assert s.wait_idle(until=lambda: s.rc.snap.seq == 2)
    finally:
        s.stop()
    row = store.export_rows(exp)[0]
    assert (row.auto_count, row.final_count) == (30, 29)


def test_worker_process_and_resume(rig) -> None:  # type: ignore[no-untyped-def]
    store, devices, exp = rig
    worker = AnalysisWorker(1)
    try:
        s = session(store, devices, exp, worker=worker)
        put_plate(devices, synth.PlateSpec(n_colonies=25, seed=7))
        assert s.wait_idle(120, until=lambda: s.rc.snap.seq == 2)
        s.stop()
        s2 = RunSession(store, devices, exp, DEFAULT_PROFILES["clear agar"], "Ana",
                        settle_s=0.01, led_settle_s=0.0, worker=worker, resume=True)  # fmt: skip
        s2.start()
        assert s2.rc.snap.seq == 2
        put_plate(devices, synth.PlateSpec(n_colonies=35, seed=8))
        assert s2.wait_idle(120, until=lambda: s2.rc.snap.seq == 3)
        s2.stop()
    finally:
        worker.close()
    assert [r.auto_count for r in store.export_rows(exp)][:2] == [25, 35]


def test_worker_failure_does_not_kill_the_run_thread(rig) -> None:  # type: ignore[no-untyped-def]
    """A broken poll is reported as an error; the thread stays alive."""
    store, devices, exp = rig

    class BrokenWorker:
        def poll(self) -> list[object]:
            raise RuntimeError("worker pipe closed")

        def close(self) -> None:
            pass

    s = session(store, devices, exp, worker=BrokenWorker())
    try:
        errors: list[str] = []
        deadline = time.monotonic() + 10.0
        while not errors and time.monotonic() < deadline:
            errors = s.drain().errors
            time.sleep(0.02)
        assert any("worker pipe closed" in e for e in errors)
        assert s._thread.is_alive()  # the thread kept running after the failure
        s.post("skip", "no plate")  # and still answers commands
        assert s.wait_idle(10.0)
    finally:
        s.stop()

"""Build plan 5.3/5.4/5.6/5.9 (Sim): a run on the simulators, end to end.

Drawer events from the SimController, settle delay, capture from the
SimCamera, files written by the store, analysis in the worker process,
results back in order, export at the end. Some plates fail on purpose.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from colcount.acquisition.capture import CaptureSequence
from colcount.acquisition.profile import DEFAULT_PROFILES
from colcount.acquisition.trigger import DrawerTrigger
from colcount.analysis.pipeline import AnalysisResult
from colcount.app.run_controller import RunController, RunState
from colcount.app.worker import AnalysisWorker
from colcount.data.plate_table import ConditionSet, DrugSpec, build_plate_table
from colcount.data.store import DataStore, ExperimentMeta
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController
from tests.data.synth import PlateSpec


def test_worker_results_in_order_and_ui_not_blocked(tmp_path: Path) -> None:
    import tifffile

    from tests.data.synth import generate

    paths = []
    for i, n in enumerate((5, 40, 15)):
        p = tmp_path / f"{i}.tiff"
        tifffile.imwrite(p, generate(PlateSpec(n_colonies=n, seed=i)).image)
        paths.append(p)
    worker = AnalysisWorker()
    try:
        ticks = 0
        jobs = [worker.submit(p, context={"i": i}) for i, p in enumerate(paths)]
        t0 = time.perf_counter()
        submit_time = time.perf_counter() - t0
        results = []
        while len(results) < 3 and time.perf_counter() - t0 < 120:
            results += worker.poll()  # never blocks: a "UI timer" keeps ticking
            ticks += 1
            time.sleep(0.01)
        assert submit_time < 0.5
        assert ticks > 10
        assert [r.job.job_id for r in results] == [j.job_id for j in jobs]
        assert [r.result["count"] for r in results if r.result] == [5, 40, 15]
        bad = worker.submit(tmp_path / "missing.tiff")
        [res] = worker.wait_all(60)
        assert res.job == bad and res.result is None and "FileNotFoundError" in res.error
    finally:
        worker.close()


def expected_count(seq: int) -> int:
    # Cycle through 20..153 so long runs stay well inside the countable range.
    return 20 + 7 * ((seq - 1) % 20)


def plate_for(seq: int, failing: dict[int, PlateSpec]) -> PlateSpec:
    return failing.get(seq, PlateSpec(n_colonies=expected_count(seq), seed=1000 + seq))


def run_sim(
    tmp_data_root: Path, n_plates: int, failing: dict[int, PlateSpec]
) -> tuple[DataStore, int, list[float]]:
    store = DataStore(tmp_data_root)
    store.add_user("Sim")
    rows = build_plate_table(ConditionSet([DrugSpec("COL", list(range(n_plates)))], [0], [3]))
    exp = store.create_experiment(ExperimentMeta("SIM", "RUN", "Sim"), rows)

    ctrl = SimController(flip_time_scale=0.0)
    ctrl.open()
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False)
    cam.open()
    seq = CaptureSequence(cam, ctrl, led_settle_s=0)
    worker = AnalysisWorker()
    done = threading.Event()
    rc = RunController(
        store, seq.run, lambda path, mode: (worker.submit(path, mode=mode) and None), DEFAULT_PROFILES["clear agar"], "Sim",
        on_change=lambda snap: done.set() if snap.state == RunState.DONE else None,
    )  # fmt: skip
    trigger_lock = threading.Lock()

    def plate_ready() -> None:
        with trigger_lock:
            rc.plate_ready()

    DrawerTrigger(ctrl, 0.01, plate_ready)
    rc.select_experiment(exp)
    per_plate: list[float] = []
    retaken: set[int] = set()
    try:
        while rc.state != RunState.DONE:
            seq_no = rc.snap.seq
            assert seq_no is not None
            spec = plate_for(seq_no, failing) if seq_no not in retaken else plate_for(seq_no, {})
            cam.set_plate(spec)  # operator puts the plate in...
            t0 = time.perf_counter()
            ctrl.set_drawer(True)  # ...and closes the drawer
            while rc.state in (RunState.READY, RunState.CAPTURING, RunState.ANALYSING):
                for res in worker.poll():  # the UI timer
                    with trigger_lock:
                        rc.analysis_done(
                            AnalysisResult.from_dict(res.result)
                        ) if res.result else rc.analysis_failed(res.error)
                if rc.state == RunState.READY and rc.snap.seq != seq_no:
                    break
                time.sleep(0.005)
            per_plate.append(time.perf_counter() - t0)
            if rc.state == RunState.BLOCKED:
                if "no_plate" in rc.snap.flags:
                    rc.skip("no plate in the drawer")
                else:  # operator fixes the plate and retakes
                    retaken.add(seq_no)
                    cam.set_plate(plate_for(seq_no, {}))
                    rc.retake()
                    while rc.state == RunState.ANALYSING:
                        for res in worker.poll():
                            rc.analysis_done(AnalysisResult.from_dict(res.result))
                        time.sleep(0.005)
            ctrl.set_drawer(False)
        assert done.is_set()
    finally:
        worker.close()
        cam.close()
        ctrl.close()
    return store, exp, per_plate


def check_run(store: DataStore, exp: int, n_plates: int, failing: dict[int, PlateSpec]) -> None:
    rows = store.export_rows(exp)
    assert [r.seq for r in rows] == list(range(1, n_plates + 1))
    for r in rows:
        if r.seq in failing and not failing[r.seq].draw_plate:
            assert r.status == "skipped"
        else:
            assert r.status == "imaged"
            # Workflow test, not an accuracy test (that is the benchmark): allow
            # the occasional touching pair that is split or merged wrongly.
            want = expected_count(r.seq)
            assert abs(r.auto_count - want) <= max(2, round(0.02 * want)), r
            assert r.flags == ()
    export = store.export_csv(exp)
    assert export.exists()


def test_sim_run_12_plates_with_failures(tmp_data_root: Path) -> None:
    from colcount.devices.synth import MODE_LEVELS

    dark = replace(MODE_LEVELS["BL"], agar=0.02, pocket=0.02)
    failing = {
        3: PlateSpec(n_colonies=0, draw_plate=False, seed=3),  # no plate -> skip
        7: replace(plate_for(7, {}), levels=dark),  # too dark -> exposure flag -> retake
        10: PlateSpec(n_colonies=0, draw_plate=False, seed=10),
    }
    store, exp, per_plate = run_sim(tmp_data_root, 12, failing)
    try:
        check_run(store, exp, 12, failing)
        assert max(per_plate) < 10  # 5.9 budget per plate without a human
    finally:
        store.close()


@pytest.mark.slow
def test_sim_run_50_plates_3_failures(tmp_data_root: Path) -> None:
    from colcount.devices.synth import MODE_LEVELS

    dark = replace(MODE_LEVELS["BL"], agar=0.02, pocket=0.02)
    failing = {
        11: PlateSpec(n_colonies=0, draw_plate=False, seed=11),
        23: replace(plate_for(23, {}), levels=dark),
        42: PlateSpec(n_colonies=0, draw_plate=False, seed=42),
    }
    store, exp, per_plate = run_sim(tmp_data_root, 50, failing)
    try:
        check_run(store, exp, 50, failing)
        assert max(per_plate) < 10
        if os.environ.get("COLCOUNT_REPORT"):
            print(
                f"per plate: max {max(per_plate):.2f} s, mean {sum(per_plate) / len(per_plate):.2f} s"
            )
    finally:
        store.close()

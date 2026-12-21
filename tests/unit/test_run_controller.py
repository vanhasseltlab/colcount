"""Build plan 5.1: RunController transitions, persistence and resume."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from colcount.acquisition.capture import CaptureResult, Frame
from colcount.acquisition.profile import DEFAULT_PROFILES, ImagingProfile
from colcount.analysis.pipeline import AnalysisResult
from colcount.app.run_controller import RUN_STATE_FILE, RunController, RunError, RunState
from colcount.data.plate_table import ConditionSet, DrugSpec, build_plate_table
from colcount.data.store import DataStore, ExperimentMeta

S = RunState
PROFILE = DEFAULT_PROFILES["clear agar"]


class Bench:
    """Fake capture + scripted analysis results."""

    def __init__(self) -> None:
        self.captures = 0
        self.script: list[AnalysisResult] = []
        self.analysed: list[Path] = []
        self.inline = True

    def capture(self, profile: ImagingProfile) -> CaptureResult:
        self.captures += 1
        img = np.full((40, 60), self.captures, np.uint16)
        now = datetime.now(UTC)
        return CaptureResult([Frame(profile.ordered()[0], img, now, 0.01)], now, 0.02)

    def analyze(self, path: Path, mode: str) -> AnalysisResult | None:
        self.analysed.append(path)
        if not self.inline:
            return None
        return self.script.pop(0) if self.script else AnalysisResult(42, [], [], params_hash="h")


def ok(n: int = 42, flags: list[str] | None = None) -> AnalysisResult:
    return AnalysisResult(n, flags or [], [], params_hash="h")


@pytest.fixture
def setup(tmp_data_root: Path):  # type: ignore[no-untyped-def]
    store = DataStore(tmp_data_root)
    rows = build_plate_table(ConditionSet([DrugSpec("COL", [0, 1])], [0], [3, 4]))  # 4 plates
    exp = store.create_experiment(ExperimentMeta("P", "E", "Ana"), rows)
    bench = Bench()
    yield store, exp, bench
    store.close()


def make(store: DataStore, bench: Bench, review: bool = False) -> RunController:
    return RunController(
        store, bench.capture, bench.analyze, PROFILE, "Ana", review_every_plate=review
    )


def test_happy_path_auto_accept(setup) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    rc = make(store, bench)
    rc.select_experiment(exp)
    assert (rc.state, rc.snap.seq) == (S.READY, 1)
    for expected_seq in (2, 3, 4):
        rc.plate_ready()
        assert (rc.state, rc.snap.seq) == (S.READY, expected_seq)
    rc.plate_ready()
    assert rc.state == S.DONE
    assert [r.status for r in store.export_rows(exp)] == ["imaged"] * 4
    assert [r.auto_count for r in store.export_rows(exp)] == [42] * 4
    assert (S.CAPTURING, S.ANALYSING) in rc.history and (S.ANALYSING, S.SHOW_RESULT) in rc.history


def test_review_every_plate_and_drawer_accepts(setup) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    rc = make(store, bench, review=True)
    rc.select_experiment(exp)
    rc.plate_ready()
    assert (rc.state, rc.snap.seq, rc.snap.auto_count) == (S.SHOW_RESULT, 1, 42)
    rc.accept()
    assert (rc.state, rc.snap.seq) == (S.READY, 2)
    rc.plate_ready()
    assert rc.state == S.SHOW_RESULT
    rc.plate_ready()  # next plate in: previous accepted, new one captured
    assert (rc.state, rc.snap.seq) == (S.SHOW_RESULT, 3)


def test_blocked_retake_and_skip(setup) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    bench.script = [ok(0, ["no_plate"]), ok(10), ok(0, ["focus"])]
    rc = make(store, bench)
    rc.select_experiment(exp)
    rc.plate_ready()
    assert rc.state == S.BLOCKED and "no_plate" in rc.snap.message
    with pytest.raises(RunError):
        rc.accept()
    rc.retake()
    assert (rc.state, rc.snap.seq) == (S.READY, 2)
    rc.plate_ready()
    assert rc.state == S.BLOCKED
    rc.skip("plate cracked")
    assert (rc.state, rc.snap.seq) == (S.READY, 3)
    rows = {r.seq: r for r in store.export_rows(exp)}
    assert rows[1].auto_count == 10  # the retake is exported
    assert rows[2].status == "skipped" and rows[2].skip_reason == "plate cracked"


def test_capture_failure_blocks_and_retake_recovers(setup) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    rc = make(store, bench)
    rc.select_experiment(exp)
    real = bench.capture

    def broken(profile: ImagingProfile) -> CaptureResult:
        raise TimeoutError("controller did not reply")

    rc._capture = broken
    rc.plate_ready()
    assert rc.state == S.BLOCKED and "controller did not reply" in rc.snap.message
    rc._capture = real
    rc.retake()
    assert (rc.state, rc.snap.seq) == (S.READY, 2)


def test_analysis_exception_flags_and_continues(setup) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    rc = make(store, bench)

    def boom(path: Path, mode: str) -> AnalysisResult:
        raise RuntimeError("segfault-ish")

    rc._analyze = boom
    rc.select_experiment(exp)
    rc.plate_ready()
    assert rc.state == S.BLOCKED and rc.snap.flags == ["analysis_error"]
    assert store.export_rows(exp)[0].status == "imaged"  # the image is kept
    rc.accept()  # operator confirms
    assert (rc.state, rc.snap.seq) == (S.READY, 2)


def test_worker_style_async_results(setup) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    bench.inline = False
    rc = make(store, bench)
    rc.select_experiment(exp)
    rc.plate_ready()
    assert rc.state == S.ANALYSING
    rc.plate_ready()  # drawer events while analysing are ignored
    assert bench.captures == 1
    rc.analysis_done(ok(7))
    assert (rc.state, rc.snap.seq) == (S.READY, 2)


def test_illegal_actions(setup) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    rc = make(store, bench)
    with pytest.raises(RunError):
        rc.accept()
    with pytest.raises(RunError):
        rc.retake()
    rc.select_experiment(exp)
    with pytest.raises(RunError):
        rc.analysis_done(ok())
    with pytest.raises(RunError):
        rc.select_experiment(exp)


def test_state_persisted_after_every_transition(setup) -> None:  # type: ignore[no-untyped-def]
    import json

    store, exp, bench = setup
    seen: list[str] = []
    rc = make(store, bench)
    folder = store.root / "Ana" / "P" / "E"
    rc._on_change = lambda snap: seen.append(
        json.loads((folder / RUN_STATE_FILE).read_text())["state"]
    )
    rc.select_experiment(exp)
    rc.plate_ready()
    assert seen == ["READY", "CAPTURING", "ANALYSING", "SHOW_RESULT", "READY"]


# ------------------------------------------------- kill and resume at each state
def run_until(rc: RunController, bench: Bench, target: RunState) -> None:
    """Drive a fresh run to ``target`` at plate 2."""
    rc.select_experiment(rc.snap.experiment_id or 0) if rc.state == S.IDLE else None
    rc.plate_ready()  # plate 1 done
    if target == S.READY:
        return
    if target == S.BLOCKED:
        bench.script = [ok(0, ["exposure"])]
        rc.plate_ready()
        return
    if target == S.SHOW_RESULT:
        rc.review_every_plate = True
        rc.plate_ready()
        return
    if target == S.ANALYSING:
        bench.inline = False
        rc.plate_ready()
        return
    if target == S.CAPTURING:

        def crash(profile: ImagingProfile) -> CaptureResult:
            raise KeyboardInterrupt  # process killed mid-capture

        rc._capture = crash
        with pytest.raises(KeyboardInterrupt):
            rc.plate_ready()


@pytest.mark.parametrize("state", [S.READY, S.CAPTURING, S.ANALYSING, S.SHOW_RESULT, S.BLOCKED])
def test_kill_and_resume_keeps_plate_sequence(setup, state: RunState) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    rc = make(store, bench)
    rc.select_experiment(exp)
    run_until(rc, bench, state)
    assert rc.state == state and rc.snap.seq == 2
    del rc  # app killed

    bench2 = Bench()
    rc2 = RunController.resume(store, exp, bench2.capture, bench2.analyze, "Ana")
    expected = {S.CAPTURING: S.READY, S.ANALYSING: S.READY}.get(state, state)
    if state == S.ANALYSING:
        assert len(bench2.analysed) == 1  # saved image analysed again, then auto-accepted
        assert rc2.snap.seq == 3
    else:
        assert (rc2.state, rc2.snap.seq) == (expected, 2)
    # Finish the run: every plate imaged, sequence intact.
    while rc2.state != S.DONE:
        if rc2.state in (S.BLOCKED,):
            rc2.retake()
        elif rc2.state == S.SHOW_RESULT:
            rc2.accept()
        else:
            rc2.plate_ready()
    statuses = [r.status for r in store.export_rows(exp)]
    assert statuses == ["imaged"] * 4


def test_resume_without_run_raises(setup) -> None:  # type: ignore[no-untyped-def]
    store, exp, bench = setup
    with pytest.raises(RunError):
        RunController.resume(store, exp, bench.capture, bench.analyze, "Ana")


def test_on_the_fly_review_stores_colonies_and_correction(setup) -> None:  # type: ignore[no-untyped-def]
    """Build plan 6.4: review mode "every plate" edits the result before accepting."""
    from colcount.analysis.measure import Colony
    from colcount.app.edit_model import EditModel

    store, exp, bench = setup
    colonies = [Colony(i + 1, 10.0 + 10 * i, 20.0, 50.0, 8.0, 0.26, 0.9, 1.0) for i in range(3)]
    bench.script = [AnalysisResult(3, [], colonies, params_hash="h")]
    rc = make(store, bench, review=True)
    rc.select_experiment(exp)
    rc.plate_ready()
    assert rc.state == S.SHOW_RESULT and rc.snap.count_id is not None
    points = store.colony_points(rc.snap.count_id)
    assert points == [(10.0, 20.0, 8.0), (20.0, 20.0, 8.0), (30.0, 20.0, 8.0)]
    model = EditModel.from_colonies(points)
    assert model.click(20.5, 20.0) == "removed"
    model.click(60.0, 60.0)
    model.click(5.0, 60.0)
    rc.accept(model.correction())
    row = store.export_rows(exp)[0]
    assert (row.auto_count, row.corrected_count, row.final_count) == (3, 4, 4)
    assert row.reviewed_by == "Ana"

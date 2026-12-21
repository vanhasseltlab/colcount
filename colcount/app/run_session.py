"""A run as the Run screen drives it (build plan 5.6), without Qt.

One background thread owns the :class:`RunController`: drawer events,
button presses and analysis results all become commands on its queue, so
the controller is only ever called from that thread and the UI thread never
waits for a capture. The UI calls :meth:`RunSession.drain` from a timer to
get the snapshots and results that happened since the last call.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tifffile

from colcount.acquisition.capture import LED_SETTLE_S, CaptureResult, CaptureSequence
from colcount.acquisition.profile import ImagingProfile
from colcount.acquisition.trigger import DrawerTrigger
from colcount.analysis.layouts import layout_from_dict
from colcount.analysis.pipeline import AnalysisResult, analyze
from colcount.app.live import LiveFeed
from colcount.app.run_controller import RunController, RunState, Snapshot
from colcount.app.worker import AnalysisWorker
from colcount.calibration.record import CalibrationRecord
from colcount.data.models import Experiment
from colcount.data.store import DataStore
from colcount.devices.manager import Devices

log = logging.getLogger(__name__)

Command = tuple[str, tuple[Any, ...], dict[str, Any]]


@dataclass
class Update:
    """What happened since the last :meth:`RunSession.drain`."""

    snapshots: list[Snapshot] = field(default_factory=list)
    results: list[tuple[Path, AnalysisResult]] = field(default_factory=list)
    drawer: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def snapshot(self) -> Snapshot | None:
        return self.snapshots[-1] if self.snapshots else None


class RunSession:
    def __init__(
        self,
        store: DataStore,
        devices: Devices,
        experiment_db_id: int,
        profile: ImagingProfile,
        operator: str,
        review_every_plate: bool = False,
        settle_s: float = 0.5,
        calibration: CalibrationRecord | None = None,
        worker: AnalysisWorker | None = None,
        live: LiveFeed | None = None,
        resume: bool = False,
        led_settle_s: float | None = None,
    ) -> None:
        self.store = store
        self.devices = devices
        self.experiment_db_id = experiment_db_id
        self.calibration = calibration
        self.worker = worker  # None: analyse inline in the run thread
        self.live = live
        with store.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            if exp is None:
                raise ValueError(f"no experiment {experiment_db_id}")
            self.count_type = exp.count_type
            self.layout_dict = dict(exp.layout_definition) if exp.layout_definition else None
        self.layout = layout_from_dict(self.layout_dict)
        self._sequence = CaptureSequence(
            devices.camera,
            devices.controller,
            LED_SETTLE_S if led_settle_s is None else led_settle_s,
        )
        self._commands: queue.Queue[Command] = queue.Queue()
        self._out_lock = threading.Lock()
        self._update = Update()
        self._paths: dict[int, Path] = {}  # worker job id -> image path
        self._stop = threading.Event()
        self.n_plates = len(store.plate_specs(experiment_db_id))
        cal_summary = calibration.to_dict() if calibration else None
        if resume:
            self.rc = RunController.resume(
                store, experiment_db_id, self._capture, self._analyze, operator,
                calibration_summary=cal_summary, on_change=self._changed,
            )  # fmt: skip
        else:
            self.rc = RunController(
                store, self._capture, self._analyze, profile, operator, review_every_plate,
                cal_summary, on_change=self._changed,
            )  # fmt: skip
        self.trigger = DrawerTrigger(
            devices.controller, settle_s, lambda: self.post("plate_ready"), self._drawer
        )
        self._thread = threading.Thread(target=self._loop, name="run", daemon=True)

    # -------------------------------------------------------------- thread
    def start(self) -> None:
        if not self.rc.snap.experiment_id:
            self.post("select_experiment", self.experiment_db_id)
        self._thread.start()

    def stop(self) -> None:
        self.trigger.close()
        self._stop.set()
        self._thread.join(timeout=30)

    def post(self, name: str, *args: Any, **kwargs: Any) -> None:
        self._commands.put((name, args, kwargs))

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                name, args, kwargs = self._commands.get(timeout=0.05)
            except queue.Empty:
                self._poll_safely()
                continue
            try:
                getattr(self.rc, name)(*args, **kwargs)
            except Exception as exc:  # report, never kill the run thread
                log.exception("run command %s failed", name)
                with self._out_lock:
                    self._update.errors.append(f"{name}: {exc}")
            self._poll_safely()

    def _poll_safely(self) -> None:
        """Polling must not kill the run thread either: a failed job is reported."""
        try:
            self._poll_worker()
        except Exception as exc:
            log.exception("polling the analysis worker failed")
            with self._out_lock:
                self._update.errors.append(f"analysis: {exc}")

    def _poll_worker(self) -> None:
        if self.worker is None:
            return
        for jr in self.worker.poll():
            path = self._paths.pop(jr.job.job_id, None)
            if path is None:  # a job from a superseded run
                log.warning("analysis result for unknown job %s", jr.job.job_id)
                continue
            if self.rc.state != RunState.ANALYSING:
                continue  # a retake or restart superseded this job
            if jr.result is None:
                self.rc.analysis_failed(jr.error)
            else:
                result = AnalysisResult.from_dict(jr.result)
                self._result(path, result)
                self.rc.analysis_done(result)

    # ------------------------------------------------------------- inject
    def _capture(self, profile: ImagingProfile) -> CaptureResult:
        if self.live is None:
            return self._sequence.run(profile)
        with self.live.paused():
            return self._sequence.run(profile)

    def flat_field_paths(self, mode: str) -> tuple[Path, Path] | None:
        """Dark frame and gain map of the calibration for ``mode`` (build plan 7.2)."""
        if self.calibration is None:
            return None
        entry = self.calibration.flat_fields.get(mode.split()[0])
        if not entry:
            return None
        return self.store.root / entry["dark"], self.store.root / entry["gain"]

    def _analyze(self, path: Path, mode: str) -> AnalysisResult | None:
        flat_paths = self.flat_field_paths(mode)
        if self.worker is not None:
            job = self.worker.submit(
                path, mode=mode, count_type=self.count_type,
                calibration=self.calibration.to_dict() if self.calibration else None,
                flat_field=flat_paths, layout=self.layout_dict,
            )  # fmt: skip
            self._paths[job.job_id] = path
            return None
        flat = None
        if flat_paths is not None:
            flat = (tifffile.imread(flat_paths[0]), tifffile.imread(flat_paths[1]))
        result = analyze(tifffile.imread(path), mode, self.count_type, self.calibration, None, flat,
                         layout=self.layout)  # fmt: skip
        self._result(path, result)
        return result

    # ------------------------------------------------------------- output
    def _changed(self, snap: Snapshot) -> None:
        with self._out_lock:
            self._update.snapshots.append(deepcopy(snap))

    def _result(self, path: Path, result: AnalysisResult) -> None:
        with self._out_lock:
            self._update.results.append((path, result))

    def _drawer(self, state: str) -> None:
        with self._out_lock:
            self._update.drawer.append(state)

    def drain(self) -> Update:
        with self._out_lock:
            out, self._update = self._update, Update()
        return out

    # ------------------------------------------------------------ actions
    def accept(self, correction: Mapping[str, Any] | None = None) -> None:
        self.post("accept", correction)

    def retake(self) -> None:
        self.post("retake")

    def skip(self, reason: str) -> None:
        self.post("skip", reason)

    def change_profile(self, profile: ImagingProfile) -> None:
        self.post("change_profile", profile)

    def capture_now(self) -> None:
        """Manual trigger (button), same as a drawer close after settling."""
        self.post("plate_ready")

    def wait_idle(self, timeout: float = 30.0, until: Callable[[], bool] | None = None) -> bool:
        """For scripts and tests: wait until the queue is empty and no analysis is pending."""
        import time

        end = time.monotonic() + timeout
        while time.monotonic() < end:
            busy = (
                not self._commands.empty()
                or bool(self._paths)
                or self.rc.state in (RunState.CAPTURING, RunState.ANALYSING)
            )
            if not busy and (until is None or until()):
                return True
            time.sleep(0.02)
        return False

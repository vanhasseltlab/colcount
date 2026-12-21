"""Run state machine (build plan 5.1, architecture §5).

::

    IDLE --select experiment--> READY(next spec)
    READY --drawer closed + settle--> CAPTURING --frames saved--> ANALYSING
    ANALYSING --ok--> SHOW_RESULT --accept (auto unless reviewing every plate)--> READY(next)
    ANALYSING --unusable--> BLOCKED --retake--> CAPTURING
                                    --skip + reason--> READY(next)
    SHOW_RESULT --drawer closed (next plate in)--> accept, then CAPTURING
    READY with no pending specs --> DONE

The controller is synchronous and has no Qt: the UI (or a test) calls
:meth:`plate_ready`, :meth:`accept`, :meth:`retake`, :meth:`skip` and feeds
analysis results back with :meth:`analysis_done`. Capturing and analysis are
injected, so the same logic runs with the simulators, the real devices, a
worker process or inline analysis.

The state is written to ``run_state.json`` in the experiment folder after
every transition; :meth:`RunController.resume` continues at the same plate
after the app was closed or crashed.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from colcount.acquisition.capture import CaptureResult
from colcount.acquisition.profile import ImagingProfile
from colcount.analysis.pipeline import AnalysisResult
from colcount.analysis.qc import is_unusable
from colcount.data.models import Experiment
from colcount.data.store import CaptureInfo, DataStore

log = logging.getLogger(__name__)

RUN_STATE_FILE = "run_state.json"


class RunState(StrEnum):
    IDLE = "IDLE"
    READY = "READY"
    CAPTURING = "CAPTURING"
    ANALYSING = "ANALYSING"
    SHOW_RESULT = "SHOW_RESULT"
    BLOCKED = "BLOCKED"
    DONE = "DONE"


class RunError(RuntimeError):
    """An action that is not allowed in the current state."""


@dataclass
class Snapshot:
    state: RunState = RunState.IDLE
    experiment_id: int | None = None
    spec_id: int | None = None
    seq: int | None = None
    image_ids: list[int] = field(default_factory=list)
    count_id: int | None = None
    auto_count: int | None = None
    flags: list[str] = field(default_factory=list)
    message: str = ""


CaptureFn = Callable[[ImagingProfile], CaptureResult]
#: Starts analysis of a saved image. Inline: returns the result. Worker: returns None
#: and the caller later passes the result to :meth:`RunController.analysis_done`.
AnalyzeFn = Callable[[Path, str], AnalysisResult | None]


class RunController:
    def __init__(
        self,
        store: DataStore,
        capture: CaptureFn,
        analyze: AnalyzeFn,
        profile: ImagingProfile,
        operator: str,
        review_every_plate: bool = False,
        calibration_summary: dict[str, Any] | None = None,
        on_change: Callable[[Snapshot], None] | None = None,
    ) -> None:
        self.store = store
        self._capture = capture
        self._analyze = analyze
        self.profile = profile
        self.operator = operator
        self.review_every_plate = review_every_plate
        self.calibration_summary = calibration_summary
        self._on_change = on_change
        self.snap = Snapshot()
        self.history: list[tuple[RunState, RunState]] = []

    # ------------------------------------------------------------ helpers
    @property
    def state(self) -> RunState:
        return self.snap.state

    def _require(self, *states: RunState) -> None:
        if self.snap.state not in states:
            allowed = ", ".join(s.value for s in states)
            raise RunError(f"not allowed in state {self.snap.state.value} (needs {allowed})")

    def _folder(self) -> Path:
        assert self.snap.experiment_id is not None
        with self.store.session() as s:
            exp = s.get(Experiment, self.snap.experiment_id)
            assert exp is not None
            return self.store.experiment_dir(exp)

    def _go(self, state: RunState, message: str = "") -> None:
        old = self.snap.state
        self.snap.state = state
        self.snap.message = message
        self.history.append((old, state))
        log.info("run: %s -> %s (plate %s) %s", old.value, state.value, self.snap.seq, message)
        self._persist()
        if self._on_change:
            self._on_change(self.snap)

    def _persist(self) -> None:
        if self.snap.experiment_id is None:
            return
        path = self._folder() / RUN_STATE_FILE
        data = asdict(self.snap)
        data["state"] = self.snap.state.value
        data["profile"] = self.profile.to_dict()
        data["review_every_plate"] = self.review_every_plate
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def _load_next(self) -> None:
        assert self.snap.experiment_id is not None
        spec = self.store.next_pending(self.snap.experiment_id)
        self.snap.image_ids, self.snap.count_id = [], None
        self.snap.auto_count, self.snap.flags = None, []
        if spec is None:
            self.snap.spec_id = self.snap.seq = None
            self.store.set_experiment_status(self.snap.experiment_id, "done")
            self._go(RunState.DONE)
        else:
            self.snap.spec_id, self.snap.seq = spec.id, spec.seq
            self._go(RunState.READY)

    # ------------------------------------------------------------ actions
    def select_experiment(self, experiment_id: int) -> None:
        self._require(RunState.IDLE, RunState.DONE)
        self.snap = Snapshot(experiment_id=experiment_id)
        self._load_next()

    def plate_ready(self) -> None:
        """Drawer closed and settled: capture the plate in the drawer."""
        if self.snap.state == RunState.SHOW_RESULT:
            self.accept()  # the operator swapped plates: previous result accepted
        if self.snap.state != RunState.READY:
            log.info("drawer closed in state %s: ignored", self.snap.state.value)
            return
        self._capture_and_analyse()

    def retake(self) -> None:
        self._require(RunState.BLOCKED, RunState.SHOW_RESULT)
        self._capture_and_analyse()

    def _capture_and_analyse(self) -> None:
        assert self.snap.spec_id is not None
        self._go(RunState.CAPTURING)
        try:
            result = self._capture(self.profile)
            frames = {f.setting.light: f.image for f in result.frames}
            first = result.primary.setting
            ids = self.store.save_capture(
                self.snap.spec_id,
                frames,
                CaptureInfo(
                    first.exposure_us, first.gain_db, first.light, result.started_at, first.frames
                ),
                profile=self.profile.to_dict(),
                calibration=self.calibration_summary,
            )
        except Exception as exc:  # never lose the run: block with a message
            log.exception("capture failed")
            self._go(RunState.BLOCKED, f"capture failed: {exc}")
            return
        self.snap.image_ids = ids
        self._go(RunState.ANALYSING)
        path = self.store.image_path(ids[0])
        try:
            inline = self._analyze(path, self.profile.ordered()[0].mode)
        except Exception as exc:
            log.exception("analysis failed")
            self.analysis_failed(str(exc))
            return
        if inline is not None:
            self.analysis_done(inline)

    def analysis_done(self, result: AnalysisResult) -> None:
        self._require(RunState.ANALYSING)
        # Spot plates: the counts that matter are per spot, below.
        region = "spots" if result.regions else "plate"
        self.snap.count_id = self.store.record_count(
            self.snap.image_ids[0], result.count, result.flags, result.algorithm_version,
            result.params_hash, result.runtime_s, region=region,
            colonies=[(c.x, c.y, c.diameter_px) for c in result.colonies],
        )  # fmt: skip
        for reg in result.regions:  # spot plates: one count per spot (build plan 8.4)
            self.store.record_count(
                self.snap.image_ids[0], reg["count"], result.flags, result.algorithm_version,
                result.params_hash, 0.0, region=reg["name"], colonies=reg["colonies"],
            )  # fmt: skip
        self.snap.auto_count, self.snap.flags = result.count, list(result.flags)
        if is_unusable(result.flags):
            self._go(RunState.BLOCKED, "unusable image: " + ", ".join(result.flags))
            return
        self._go(RunState.SHOW_RESULT)
        if not self.review_every_plate:
            self.accept()

    def analysis_failed(self, error: str) -> None:
        """Analysis raised: the image is saved; flag it and let the operator decide."""
        self._require(RunState.ANALYSING)
        self.snap.flags = ["analysis_error"]
        self._go(RunState.BLOCKED, f"analysis failed: {error}")

    def accept(self, correction: Mapping[str, Any] | None = None) -> None:
        """Accept the shown result and go to the next plate.

        ``correction`` is the on-the-fly review (build plan 6.4): keyword
        arguments for ``DataStore.add_correction`` as ``EditModel.correction()``
        returns them, stored for the operator.
        """
        self._require(RunState.SHOW_RESULT, RunState.BLOCKED)
        if self.snap.state == RunState.BLOCKED and not self.snap.flags == ["analysis_error"]:
            raise RunError("an unusable image cannot be accepted: retake or skip")
        if correction is not None:
            if self.snap.count_id is None:
                raise RunError("no count to correct")
            self.store.add_correction(self.snap.count_id, self.operator, **correction)
        self._load_next()

    def change_profile(self, profile: ImagingProfile) -> None:
        """Use another imaging profile from the next capture on (logged, build plan 7.5)."""
        self._require(RunState.READY, RunState.BLOCKED, RunState.SHOW_RESULT)
        assert self.snap.experiment_id is not None
        self.store.change_profile(self.snap.experiment_id, profile.to_dict(), self.operator)
        self.profile = profile
        self._persist()

    def skip(self, reason: str) -> None:
        self._require(RunState.READY, RunState.BLOCKED, RunState.SHOW_RESULT)
        assert self.snap.spec_id is not None
        self.store.skip_plate(self.snap.spec_id, reason, self.operator)
        self._load_next()

    # ------------------------------------------------------------- resume
    @classmethod
    def resume(
        cls, store: DataStore, experiment_id: int, capture: CaptureFn, analyze: AnalyzeFn,
        operator: str, **kwargs: Any,
    ) -> RunController:  # fmt: skip
        """Continue a run after a restart. States are resumed as:

        - READY, BLOCKED, SHOW_RESULT, DONE: as they were;
        - CAPTURING (no image saved): READY at the same plate;
        - ANALYSING: the saved image is analysed again.
        """
        with store.session() as s:
            exp = s.get(Experiment, experiment_id)
            if exp is None:
                raise RunError(f"no experiment {experiment_id}")
            path = store.experiment_dir(exp) / RUN_STATE_FILE
        if not path.exists():
            raise RunError("this experiment has no run to resume")
        data = json.loads(path.read_text("utf-8"))
        profile = ImagingProfile.from_dict(data.pop("profile"))
        review = data.pop("review_every_plate", False)
        rc = cls(store, capture, analyze, profile, operator, review_every_plate=review, **kwargs)
        snap = Snapshot(**{**data, "state": RunState(data["state"])})
        rc.snap = snap
        if snap.state == RunState.CAPTURING or (
            snap.state == RunState.ANALYSING and not snap.image_ids
        ):
            rc._go(RunState.READY, "resumed: capture was interrupted")
        elif snap.state == RunState.ANALYSING:
            rc._go(RunState.ANALYSING, "resumed: analysing the saved image again")
            inline = analyze(store.image_path(snap.image_ids[0]), profile.ordered()[0].mode)
            if inline is not None:
                rc.analysis_done(inline)
        elif snap.state == RunState.READY and snap.spec_id is not None:
            # The plate may have been handled by a later action before the crash.
            rc._load_next()
        else:
            rc._go(snap.state, "resumed")
        return rc

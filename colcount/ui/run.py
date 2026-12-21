"""Run screen (build plan 5.6, 6.4, 5.7).

Large next-plate label, live view, last image with overlay and count, flags,
progress, Accept / Retake / Skip / Back as keys and big buttons. Unusable
images block the run until the operator retakes or skips with a reason.
With review mode "every plate" a click on the result adds or removes a
colony before accepting.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import tifffile
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from colcount.acquisition.profile import DEFAULT_PROFILES, ImagingProfile
from colcount.acquisition.profile_library import ProfileLibrary
from colcount.analysis.pipeline import AnalysisResult
from colcount.app.context import AppContext
from colcount.app.edit_model import EditModel
from colcount.app.run_controller import RunState, Snapshot
from colcount.app.run_session import RunSession
from colcount.data.models import Experiment
from colcount.data.review import plate_label
from colcount.devices import synth
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController
from colcount.ui.common import LIVE_LEVELS, ImageView, big_button
from colcount.ui.main_window import MainWindow, Screen

SKIP_REASONS = ("no plate", "plate cracked or contaminated", "wrong plate", "other")


class RunScreen(Screen):
    title = "Run"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QVBoxLayout(self)
        self.next_label = QLabel("")
        self.next_label.setStyleSheet("font-size: 34px; font-weight: 700;")
        root.addWidget(self.next_label)
        self.state_label = QLabel("")
        self.state_label.setStyleSheet("font-size: 18px;")
        root.addWidget(self.state_label)

        views = QHBoxLayout()
        live_col = QVBoxLayout()
        live_col.addWidget(QLabel("Live view"))
        self.live_view = ImageView()
        live_col.addWidget(self.live_view, 1)
        self.drawer_label = QLabel("Drawer: ?")
        live_col.addWidget(self.drawer_label)
        views.addLayout(live_col, 1)
        res_col = QVBoxLayout()
        self.count_label = QLabel("Last plate: –")
        self.count_label.setStyleSheet("font-size: 24px; font-weight: 600;")
        res_col.addWidget(self.count_label)
        self.result_view = ImageView()
        self.result_view.clicked.connect(self._result_clicked)
        res_col.addWidget(self.result_view, 1)
        self.flags_label = QLabel("")
        self.flags_label.setWordWrap(True)
        res_col.addWidget(self.flags_label)
        views.addLayout(res_col, 2)
        root.addLayout(views, 1)

        self.progress = QProgressBar()
        self.progress.setFormat("%v of %m plates")
        root.addWidget(self.progress)

        buttons = QHBoxLayout()
        self.accept_btn = big_button("Accept", "Enter", "#2e7d32")
        self.accept_btn.setShortcut("Return")
        self.accept_btn.clicked.connect(self.accept)
        self.retake_btn = big_button("Retake", "R")
        self.retake_btn.setShortcut("R")
        self.retake_btn.clicked.connect(self.retake)
        self.skip_btn = big_button("Skip", "S", "#c62828")
        self.skip_btn.setShortcut("S")
        self.skip_btn.clicked.connect(self._skip_dialog)
        self.capture_btn = big_button("Capture now", "C")
        self.capture_btn.setShortcut("C")
        self.capture_btn.clicked.connect(self.capture_now)
        self.back_btn = big_button("Back", "Esc")
        self.back_btn.setShortcut("Esc")
        self.back_btn.clicked.connect(self.back)
        for b in (self.accept_btn, self.retake_btn, self.skip_btn, self.capture_btn, self.back_btn):
            buttons.addWidget(b)
        root.addLayout(buttons)

        extra = QHBoxLayout()
        self.undo_btn = QPushButton("Undo edit [Ctrl+Z]")
        self.undo_btn.setShortcut("Ctrl+Z")
        self.undo_btn.clicked.connect(self._undo)
        extra.addWidget(self.undo_btn)
        self.profile_btn = QPushButton("Change imaging profile…")
        self.profile_btn.clicked.connect(self._profile_dialog)
        extra.addWidget(self.profile_btn)
        self.reassign_btn = QPushButton("Reassign a plate…")
        self.reassign_btn.clicked.connect(self._reassign_dialog)
        extra.addWidget(self.reassign_btn)
        self.sim_btn = QPushButton("Simulate: put a plate in [Space]")
        self.sim_btn.setShortcut("Space")
        self.sim_btn.clicked.connect(lambda _checked=False: self.simulate_plate())
        extra.addWidget(self.sim_btn)
        extra.addStretch(1)
        root.addLayout(extra)

        self.session: RunSession | None = None
        self.snap = Snapshot()
        self.edit: EditModel | None = None
        self.review_every_plate = False
        self.labels: dict[int, str] = {}
        self._live_serial = 0
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.tick)
        self.errors: list[str] = []

    # ----------------------------------------------------------- lifecycle
    def enter(self, experiment_db_id: int | None = None, resume: bool = False, **_: Any) -> None:
        if experiment_db_id is None:
            self.go("home")
            return
        store = self.ctx.store
        with store.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            assert exp is not None
            profile_dict = store._profile_dict(s, exp)
            self.review_every_plate = exp.review_mode == "every_plate"
            title = f"{exp.project.project_id} {exp.experiment_id}"
        profile = (
            ImagingProfile.from_dict(profile_dict)
            if profile_dict
            else DEFAULT_PROFILES["clear agar"]
        )
        self.labels = {sp.id: plate_label(sp) for sp in store.plate_specs(experiment_db_id)}
        self.seqs = {sp.id: sp.seq for sp in store.plate_specs(experiment_db_id)}
        self.window_.setWindowTitle(f"colcount – run {title}")
        self.sim_btn.setVisible(isinstance(self.ctx.devices.controller, SimController))
        self.ctx.live.start()
        self.session = RunSession(
            store, self.ctx.devices, experiment_db_id, profile, self.ctx.operator,
            review_every_plate=self.review_every_plate,
            settle_s=self.ctx.settings.run.settle_delay_s,
            calibration=self.ctx.calibration(), worker=self.ctx.worker,
            live=self.ctx.live, resume=resume,
        )  # fmt: skip
        self.progress.setMaximum(self.session.n_plates)
        self._show(self.session.rc.snap)
        self.session.start()
        self.timer.start()

    def leave(self) -> None:
        self.timer.stop()
        if self.session is not None:
            self.session.stop()
            self.session = None
        self.ctx.live.stop()

    # ---------------------------------------------------------------- tick
    def tick(self) -> None:
        serial, frame = self.ctx.live.latest(self._live_serial)
        if frame is not None:
            self._live_serial = serial
            self.live_view.set_image(frame, scale=self.ctx.live.binning, levels=LIVE_LEVELS)
        if self.session is None:
            return
        up = self.session.drain()
        for state in up.drawer:
            self.drawer_label.setText(f"Drawer: {state.lower()}")
        for path, result in up.results:
            self._show_result(path, result)
        for err in up.errors:
            self.errors.append(err)
            self.state_label.setText(f"Error: {err}")
        if up.snapshot is not None:
            self._show(up.snapshot)

    def _show(self, snap: Snapshot) -> None:
        self.snap = snap
        state = snap.state
        if snap.spec_id is not None and state != RunState.DONE:
            self.next_label.setText(f"Plate {snap.seq}:  {self.labels.get(snap.spec_id, '')}")
        elif state == RunState.DONE:
            self.next_label.setText("All plates done")
        text = {
            RunState.READY: "Put the plate in and close the drawer",
            RunState.CAPTURING: "Capturing…",
            RunState.ANALYSING: "Counting…",
            RunState.SHOW_RESULT: "Check the count, then Accept (or put the next plate in)",
            RunState.BLOCKED: "BLOCKED: " + snap.message,
            RunState.DONE: "Run complete",
            RunState.IDLE: "",
        }[state]
        self.state_label.setText(text)
        blocked = state == RunState.BLOCKED
        self.state_label.setStyleSheet(
            "font-size: 18px;"
            + (" color: white; background: #c62828; padding: 6px;" if blocked else "")
        )
        self.accept_btn.setEnabled(
            state == RunState.SHOW_RESULT or (blocked and snap.flags == ["analysis_error"])
        )
        self.retake_btn.setEnabled(state in (RunState.BLOCKED, RunState.SHOW_RESULT))
        self.skip_btn.setEnabled(state in (RunState.READY, RunState.BLOCKED, RunState.SHOW_RESULT))
        self.capture_btn.setEnabled(state == RunState.READY)
        self.undo_btn.setEnabled(self.edit is not None and self.edit.can_undo)
        if self.session is not None:
            done = sum(1 for sp in self.ctx.store.plate_specs(self.session.experiment_db_id)
                       if sp.status in ("imaged", "skipped"))  # fmt: skip
            self.progress.setValue(done)

    def _show_result(self, path: Path, result: AnalysisResult) -> None:
        try:
            img = tifffile.imread(path)
            self.result_view.set_image(img)
        except Exception as exc:
            self.flags_label.setText(f"cannot show image: {exc}")
        if result.regions:  # spot plate: show the spot circles and their counts
            circles = [((r["x_px"], r["y_px"], 2 * r["r_px"]), "#1565c0") for r in result.regions]
            self.result_view.set_markers(
                [(c.x, c.y, c.diameter_px) for c in result.colonies], extra=circles
            )
            per_spot = "  ".join(f"{r['name']}:{r['count']}" for r in result.regions)
            self.count_label.setText(f"Last plate: {result.count} colonies")
            self.flags_label.setText(
                f"Flags: {', '.join(result.flags) or 'none'}\nSpots: {per_spot}"
            )
            self.edit = None
            return
        pts = [(c.x, c.y, c.diameter_px) for c in result.colonies]
        self.edit = EditModel.from_colonies(pts) if self.review_every_plate else None
        self.result_view.set_markers(pts)
        self.count_label.setText(f"Last plate: {result.count} colonies")
        self.flags_label.setText("Flags: " + (", ".join(result.flags) or "none"))

    def _refresh_edit(self) -> None:
        if self.edit is None:
            return
        pts = [(p.x, p.y, p.d) for p in self.edit.points if p.auto]
        added = [((p.x, p.y, 0.0), "#00c853") for p in self.edit.points if not p.auto]
        self.result_view.set_markers(pts, extra=added)
        self.count_label.setText(f"Last plate: {self.edit.corrected_count} colonies (edited)")
        self.undo_btn.setEnabled(self.edit.can_undo)

    def _result_clicked(self, x: float, y: float) -> None:
        if self.edit is not None and self.snap.state == RunState.SHOW_RESULT:
            self.edit.click(x, y)
            self._refresh_edit()

    def _undo(self) -> None:
        if self.edit is not None and self.edit.undo():
            self._refresh_edit()

    # ------------------------------------------------------------- actions
    def accept(self) -> None:
        if self.session is None:
            return
        correction = self.edit.correction() if self.edit is not None and self.edit.changed else None
        self.session.accept(correction)
        self.edit = None

    def retake(self) -> None:
        if self.session is not None:
            self.session.retake()

    def skip(self, reason: str) -> None:
        if self.session is not None and reason.strip():
            self.session.skip(reason)

    def _skip_dialog(self) -> None:
        reason, ok = QInputDialog.getItem(
            self, "Skip plate", "Reason:", list(SKIP_REASONS), 0, True
        )
        if ok:
            self.skip(reason)

    def capture_now(self) -> None:
        if self.session is not None:
            self.session.capture_now()

    def back(self) -> None:
        self.go("home")

    def simulate_plate(self, n_colonies: int | None = None) -> None:
        """Simulator only: a new synthetic plate, drawer opened and closed."""
        ctrl = self.ctx.devices.controller
        cam = self.ctx.devices.camera
        if not isinstance(ctrl, SimController):
            return
        if isinstance(cam, SimCamera):
            n = n_colonies if n_colonies is not None else random.randint(30, 250)
            cam.set_plate(synth.PlateSpec(n_colonies=n, seed=random.randint(0, 10**6)))
        ctrl.set_drawer(False)
        ctrl.set_drawer(True)

    def change_profile(self, name: str) -> None:
        if self.session is not None:
            self.session.change_profile(ProfileLibrary(self.ctx.store.root).get(name))

    def _profile_dialog(self) -> None:
        names = ProfileLibrary(self.ctx.store.root).names()
        current = self.session.rc.profile.name if self.session else ""
        idx = names.index(current) if current in names else 0
        name, ok = QInputDialog.getItem(self, "Imaging profile", "Use from the next plate:",
                                        names, idx, False)  # fmt: skip
        if ok:
            self.change_profile(name)

    # ------------------------------------------------------------ reassign
    def _reassign_dialog(self) -> None:
        if self.session is None:
            return
        specs = self.ctx.store.plate_specs(self.session.experiment_db_id)
        imaged = [s for s in specs if s.status == "imaged"]
        pending = [s for s in specs if s.status == "pending" and s.id != self.snap.spec_id]
        if not imaged or not pending:
            QMessageBox.information(self, "Reassign", "Needs an imaged and a pending plate.")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Reassign images to another plate")
        form = QFormLayout(dlg)
        src, dst = QComboBox(), QComboBox()
        for s in imaged:
            src.addItem(f"{s.seq}: {self.labels[s.id]}", s.id)
        for s in pending:
            dst.addItem(f"{s.seq}: {self.labels[s.id]}", s.id)
        form.addRow("Imaged plate", src)
        form.addRow("Really was", dst)
        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            names = self.ctx.store.reassign_images(
                src.currentData(), dst.currentData(), self.ctx.operator
            )
            QMessageBox.information(self, "Reassign", "Renamed:\n" + "\n".join(names))

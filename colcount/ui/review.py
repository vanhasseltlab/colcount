"""Review screen (build plan 6.1, 6.2): queue with filters and the overlay editor."""

from __future__ import annotations

from typing import Any

import tifffile
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)
from sqlalchemy import select

from colcount.app.context import AppContext
from colcount.app.edit_model import EditModel
from colcount.data.models import Experiment
from colcount.data.review import ReviewFilter, ReviewItem, ReviewQueue
from colcount.ui.common import ImageView, big_button
from colcount.ui.main_window import MainWindow, Screen


class ReviewScreen(Screen):
    title = "Review"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QVBoxLayout(self)
        filt = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["flagged", "sample", "all"])
        filt.addWidget(QLabel("Show"))
        filt.addWidget(self.mode)
        self.fraction = QDoubleSpinBox()
        self.fraction.setRange(0.01, 1.0)
        self.fraction.setSingleStep(0.05)
        filt.addWidget(QLabel("sample fraction"))
        filt.addWidget(self.fraction)
        self.experiment = QComboBox()
        filt.addWidget(QLabel("experiment"))
        filt.addWidget(self.experiment, 1)
        self.unreviewed = QCheckBox("unreviewed only")
        self.unreviewed.setChecked(True)
        filt.addWidget(self.unreviewed)
        apply = QPushButton("Apply")
        apply.clicked.connect(self.apply_filter)
        filt.addWidget(apply)
        root.addLayout(filt)

        self.header = QLabel("")
        self.header.setStyleSheet("font-size: 22px; font-weight: 600;")
        root.addWidget(self.header)
        self.view = ImageView()
        self.view.clicked.connect(self._clicked)
        root.addWidget(self.view, 1)

        edit = QHBoxLayout()
        self.count_label = QLabel("")
        self.count_label.setStyleSheet("font-size: 20px;")
        edit.addWidget(self.count_label)
        self.use_override = QCheckBox("override count")
        self.use_override.toggled.connect(self._override_changed)
        edit.addWidget(self.use_override)
        self.override = QSpinBox()
        self.override.setRange(0, 100000)
        self.override.valueChanged.connect(self._override_changed)
        edit.addWidget(self.override)
        self.comment = QLineEdit()
        self.comment.setPlaceholderText("comment")
        self.comment.editingFinished.connect(
            lambda: self.edit.set_comment(self.comment.text()) if self.edit else None
        )
        edit.addWidget(self.comment, 1)
        root.addLayout(edit)

        nav = QHBoxLayout()
        for text, key, fn, colour in (
            ("Previous", "P", self.previous, ""),
            ("Undo", "Ctrl+Z", self.undo, ""),
            ("Redo", "Ctrl+Y", self.redo, ""),
            ("Next (no change)", "N", self.next, ""),
            ("Save and next", "Enter", self.save_and_next, "#2e7d32"),
            ("Back", "Esc", lambda: self.go("home"), ""),
        ):
            b = big_button(text, key, colour)
            b.setShortcut("Return" if key == "Enter" else key)
            b.clicked.connect(fn)
            nav.addWidget(b)
        root.addLayout(nav)
        self.queue: ReviewQueue | None = None
        self.edit: EditModel | None = None

    # ----------------------------------------------------------- lifecycle
    def enter(self, experiment_db_id: int | None = None, **_: Any) -> None:
        self.fraction.setValue(self.ctx.settings.run.review_sample_fraction)
        self.experiment.clear()
        self.experiment.addItem("all experiments", None)
        with self.ctx.store.session() as s:
            for e in s.scalars(select(Experiment).order_by(Experiment.created.desc())):
                self.experiment.addItem(f"{e.project.project_id} {e.experiment_id}", e.id)
        if experiment_db_id is not None:
            self.experiment.setCurrentIndex(max(0, self.experiment.findData(experiment_db_id)))
        self.apply_filter()

    def current_filter(self) -> ReviewFilter:
        return ReviewFilter(
            mode=self.mode.currentText(),  # type: ignore[arg-type]
            sample_fraction=self.fraction.value(),
            experiment_db_id=self.experiment.currentData(),
            unreviewed_only=self.unreviewed.isChecked(),
        )

    def apply_filter(self) -> None:
        self.queue = ReviewQueue(self.ctx.store, self.current_filter())
        self.load(self.queue.current)

    # ---------------------------------------------------------------- item
    def load(self, item: ReviewItem | None) -> None:
        self.edit = None
        if item is None or self.queue is None:
            self.header.setText("Nothing (more) to review with this filter")
            self.view.set_markers([])
            self.count_label.setText("")
            return
        self.header.setText(
            f"{self.queue.position + 1} of {len(self.queue)}:  "
            f"{item.project_id} {item.experiment_id}"
            f"  plate {item.seq}  {item.label}   flags: {', '.join(item.flags) or 'none'}"
        )
        try:
            self.view.set_image(tifffile.imread(self.queue.image_path(item)))
        except Exception as exc:
            self.header.setText(f"cannot read image: {exc}")
        self.edit = EditModel.from_colonies(self.ctx.store.colony_points(item.count_id))
        self.use_override.blockSignals(True)
        self.use_override.setChecked(False)
        self.use_override.blockSignals(False)
        self.override.blockSignals(True)
        self.override.setValue(item.final_count)
        self.override.blockSignals(False)
        self.comment.setText("")
        self._refresh()

    def _refresh(self) -> None:
        if self.edit is None or self.queue is None or self.queue.current is None:
            return
        auto = [(p.x, p.y, p.d) for p in self.edit.points if p.auto]
        added = [((p.x, p.y, 0.0), "#00c853") for p in self.edit.points if not p.auto]
        self.view.set_markers(auto, extra=added)
        it = self.queue.current
        self.count_label.setText(f"auto {it.auto_count}  →  {self.edit.corrected_count}")

    def _clicked(self, x: float, y: float) -> None:
        if self.edit is not None:
            self.edit.click(x, y)
            self._refresh()

    def _override_changed(self, *_: object) -> None:
        if self.edit is not None:
            self.edit.set_override(self.override.value() if self.use_override.isChecked() else None)
            self._refresh()

    def undo(self) -> None:
        if self.edit is not None and self.edit.undo():
            self._refresh()

    def redo(self) -> None:
        if self.edit is not None and self.edit.redo():
            self._refresh()

    # ----------------------------------------------------------------- nav
    def save_and_next(self) -> None:
        if self.queue is None or self.queue.current is None or self.edit is None:
            return
        self.edit.set_comment(self.comment.text())
        self.ctx.store.add_correction(self.queue.current.count_id, self.ctx.operator or "unknown",
                                      **self.edit.correction())  # fmt: skip
        if self.queue.filter.unreviewed_only:
            self.queue.refresh()  # the saved plate leaves the queue
        else:
            self.queue.refresh()
            self.queue.next()
        self.load(self.queue.current)

    def next(self) -> None:
        if self.queue is not None:
            self.load(self.queue.next())

    def previous(self) -> None:
        if self.queue is not None:
            self.load(self.queue.previous())

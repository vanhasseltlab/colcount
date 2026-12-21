"""Validation screen (build plan 9.2): import manual counts, match, export for R."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from sqlalchemy import select

from colcount.app.context import AppContext
from colcount.data.models import Experiment
from colcount.data.validation import (
    TEMPLATE,
    MatchedRow,
    ValidationError,
    agreement,
    export_validation,
    match,
    parse_manual_counts,
)
from colcount.ui.common import big_button
from colcount.ui.main_window import MainWindow, Screen

COLUMNS = ("seq", "image_file", "region", "counter", "manual", "app", "difference", "%")


class ValidationScreen(Screen):
    title = "Validation"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Experiment"))
        self.experiment = QComboBox()
        top.addWidget(self.experiment, 1)
        root.addLayout(top)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        root.addWidget(self.table, 1)
        self.summary = QLabel("Import a sheet with one or two manual counts per plate.")
        self.summary.setStyleSheet("font-size: 16px;")
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        buttons = QHBoxLayout()
        for text, fn in (
            ("Save template", self._template),
            ("Import manual counts", self._import),
            ("Export validation CSV", self._export),
        ):
            b = big_button(text)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        back = big_button("Back", "Esc")
        back.setShortcut("Esc")
        back.clicked.connect(lambda: self.go("home"))
        buttons.addWidget(back)
        root.addLayout(buttons)
        self.rows: list[MatchedRow] = []
        self.sheet: Path | None = None

    def enter(self, experiment_db_id: int | None = None, **_: Any) -> None:
        self.experiment.clear()
        with self.ctx.store.session() as s:
            for e in s.scalars(select(Experiment).order_by(Experiment.created.desc())):
                self.experiment.addItem(f"{e.project.project_id} {e.experiment_id}", e.id)
        if experiment_db_id is not None:
            self.experiment.setCurrentIndex(max(0, self.experiment.findData(experiment_db_id)))

    def _template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save template", "manual_counts.csv", "CSV (*.csv)"
        )
        if path:
            Path(path).write_text(TEMPLATE, encoding="utf-8")

    def import_sheet(self, path: Path) -> None:
        exp = self.experiment.currentData()
        if exp is None:
            return
        self.rows = match(self.ctx.store, exp, parse_manual_counts(path.read_text("utf-8-sig")))
        self.sheet = path
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            rel = r.relative_difference
            values = [r.seq, r.image_file, r.region, r.counter, r.manual_count, r.final_count,
                      r.difference, "" if rel is None else f"{rel:+.1%}"]  # fmt: skip
            for j, v in enumerate(values):
                self.table.setItem(i, j, QTableWidgetItem(str(v)))
        a = agreement(self.rows)
        parts = [f"{a.n_plates} plates, {a.n_counts} manual counts"]
        if a.mean_relative_difference is not None:
            parts.append(f"app vs manual: {a.mean_relative_difference:.1%} mean")
            parts.append(f"{a.max_relative_difference:.1%} worst")
            parts.append(f"{a.within_5_percent:.0%} within 5 %")
        if a.between_counters is not None:
            parts.append(f"between counters: {a.between_counters:.1%}")
        self.summary.setText(" · ".join(parts))

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Manual counts", "", "CSV (*.csv)")
        if not path:
            return
        try:
            self.import_sheet(Path(path))
        except ValidationError as exc:
            QMessageBox.warning(self, "Import", str(exc))

    def export(self) -> Path | None:
        exp = self.experiment.currentData()
        if exp is None or self.sheet is None:
            self.summary.setText("Import a sheet first.")
            return None
        out, stats = export_validation(self.ctx.store, exp, self.sheet)
        self.summary.setText(f"Written: {out}  ({stats.n_counts} counts)")
        return out

    def _export(self) -> None:
        try:
            self.export()
        except ValidationError as exc:
            QMessageBox.warning(self, "Export", str(exc))

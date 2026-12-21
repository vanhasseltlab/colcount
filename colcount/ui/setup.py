"""Experiment setup screen (build plan 5.5), bound to :class:`SetupModel`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from colcount.acquisition.profile_library import ProfileLibrary
from colcount.app.context import AppContext
from colcount.app.region_editor import LayoutLibrary
from colcount.app.setup_model import REVIEW_MODES, TABLE_COLUMNS, SetupModel
from colcount.data.csv_import import template_text
from colcount.ui.common import big_button
from colcount.ui.main_window import MainWindow, Screen

META_FIELDS = (
    ("project_id", "Project ID"),
    ("experiment_id", "Experiment ID"),
    ("species", "Species"),
    ("strain", "Strain"),
    ("medium", "Medium"),
    ("concentration_unit", "Concentration unit"),
    ("notes", "Notes"),
)


class SetupScreen(Screen):
    title = "Experiment setup"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        self.model = SetupModel()
        root = QHBoxLayout(self)

        left = QVBoxLayout()
        meta_box = QGroupBox("Experiment")
        form = QFormLayout(meta_box)
        self.meta_edits: dict[str, QLineEdit] = {}
        for key, label in META_FIELDS:
            e = QLineEdit()
            e.textChanged.connect(lambda text, k=key: self.model.meta.__setitem__(k, text))
            self.meta_edits[key] = e
            form.addRow(label, e)
        self.count_type = QComboBox()
        self.count_type.addItems(["CFU", "PFU"])
        self.count_type.currentTextChanged.connect(self._count_type)
        form.addRow("Count type", self.count_type)
        self.profile = QComboBox()
        self.profile.currentTextChanged.connect(self._profile_changed)
        form.addRow("Imaging profile", self.profile)
        self.layout_box = QComboBox()
        self.layout_box.currentTextChanged.connect(self._layout_changed)
        form.addRow("Plate layout", self.layout_box)
        self.review = QComboBox()
        self.review.addItems(list(REVIEW_MODES))
        self.review.currentTextChanged.connect(lambda m: setattr(self.model, "review_mode", m))
        form.addRow("Review mode", self.review)
        left.addWidget(meta_box)

        cond_box = QGroupBox("Condition builder")
        cf = QFormLayout(cond_box)
        self.drugs = QPlainTextEdit("control: 0\nCOL: 0.5 1 2 4")
        self.drugs.setToolTip("One drug per line: name: concentrations")
        self.drugs.setMaximumHeight(90)
        cf.addRow("Drugs", self.drugs)
        self.times = QLineEdit("0 2 4 6 24")
        cf.addRow("Time points (h)", self.times)
        self.dilutions = QLineEdit("2 3 4")
        cf.addRow("Dilutions (10^-n)", self.dilutions)
        self.replicates = QSpinBox()
        self.replicates.setRange(1, 20)
        cf.addRow("Replicates", self.replicates)
        self.volume = QDoubleSpinBox()
        self.volume.setRange(1, 1000)
        self.volume.setValue(100)
        cf.addRow("Volume (µl)", self.volume)
        build = QPushButton("Build plate table")
        build.clicked.connect(self._build)
        cf.addRow(build)
        left.addWidget(cond_box)
        left.addStretch(1)
        root.addLayout(left, 1)

        right = QVBoxLayout()
        tools = QHBoxLayout()
        for text, fn in (
            ("Import CSV", self._import),
            ("Save template", self._template),
            ("Fill down [Ctrl+D]", self._fill_down),
            ("Insert row", self._insert),
            ("Delete rows", self._delete),
        ):
            b = QPushButton(text)
            b.clicked.connect(fn)
            tools.addWidget(b)
        right.addLayout(tools)
        self.table = QTableWidget(0, len(TABLE_COLUMNS))
        self.table.setHorizontalHeaderLabels([c for c, _ in TABLE_COLUMNS])
        self.table.itemChanged.connect(self._cell_changed)
        right.addWidget(self.table, 1)
        QShortcut(QKeySequence("Ctrl+D"), self, self._fill_down)
        self.info = QLabel("")
        self.errors = QLabel("")
        self.errors.setStyleSheet("color: #c62828;")
        self.errors.setWordWrap(True)
        right.addWidget(self.info)
        right.addWidget(self.errors)
        bottom = QHBoxLayout()
        cancel = big_button("Cancel", "Esc")
        cancel.setShortcut("Esc")
        cancel.clicked.connect(lambda: self.go("home"))
        self.create_btn = big_button("Create and start run", "Ctrl+Enter", "#2e7d32")
        self.create_btn.setShortcut("Ctrl+Return")
        self.create_btn.clicked.connect(self.create_experiment)
        bottom.addWidget(cancel)
        bottom.addWidget(self.create_btn)
        right.addLayout(bottom)
        root.addLayout(right, 2)
        self._loading = False

    # ----------------------------------------------------------- lifecycle
    def enter(self, **kwargs: Any) -> None:
        self.model = SetupModel.from_last(self.ctx.store, self.ctx.operator)
        for key, e in self.meta_edits.items():
            e.setText(str(self.model.meta.get(key) or ""))
        self.count_type.setCurrentText(self.model.meta.get("count_type", "CFU"))
        self.profile.blockSignals(True)
        self.profile.clear()
        self.profile.addItems(ProfileLibrary(self.ctx.store.root).names())
        self.profile.blockSignals(False)
        self.profile.setCurrentText(self.model.profile.name)
        self.review.setCurrentText(self.model.review_mode)
        self.layout_box.blockSignals(True)
        self.layout_box.clear()
        self.layout_box.addItems(["spread", *LayoutLibrary(self.ctx.store.root).names()])
        self.layout_box.blockSignals(False)
        carried = self.model.layout
        names = [self.layout_box.itemText(i) for i in range(self.layout_box.count())]
        if carried is not None and carried.name not in names:
            self.layout_box.addItem(carried.name)
        self.layout_box.setCurrentText(carried.name if carried else "spread")
        self._refresh_table()

    # ---------------------------------------------------------------- edit
    def _layout_changed(self, name: str) -> None:
        if not name or name == "spread":
            self.model.layout = None
        elif self.model.layout is None or self.model.layout.name != name:
            self.model.layout = LayoutLibrary(self.ctx.store.root).get(name)

    def _profile_changed(self, name: str) -> None:
        if name:
            self.model.profile = ProfileLibrary(self.ctx.store.root).get(name)

    def _count_type(self, t: str) -> None:
        self.model.meta["count_type"] = t
        if t == "PFU":
            self.profile.setCurrentText("PFU")

    def _build(self) -> None:
        drugs: dict[str, str] = {}
        for line in self.drugs.toPlainText().splitlines():
            if ":" in line:
                name, concs = line.split(":", 1)
                drugs[name.strip()] = concs
        try:
            self.model.build(drugs, self.times.text(), self.dilutions.text(),
                             self.replicates.value(), self.volume.value())  # fmt: skip
        except ValueError as exc:
            self.errors.setText(str(exc))
            return
        self._refresh_table()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import plate table", "", "CSV (*.csv)")
        if path:
            self.import_csv(Path(path))

    def import_csv(self, path: Path) -> None:
        try:
            self.model.import_csv(path)
        except Exception as exc:
            QMessageBox.warning(self, "Import", str(exc))
            return
        self._refresh_table()

    def _template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save template", "plate_table.csv", "CSV (*.csv)"
        )
        if path:
            Path(path).write_text(template_text(), encoding="utf-8")

    def _selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _fill_down(self) -> None:
        rows = self._selected_rows()
        col = self.table.currentColumn()
        if len(rows) < 2 or col < 0:
            return
        self.model.fill_down(TABLE_COLUMNS[col][0], rows[0], rows[-1])
        self._refresh_table()

    def _insert(self) -> None:
        row = self.table.currentRow()
        self.model.insert_row(row + 1 if row >= 0 else len(self.model.rows))
        self._refresh_table()

    def _delete(self) -> None:
        self.model.delete_rows(self._selected_rows())
        self._refresh_table()

    def _cell_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        try:
            self.model.set_cell(item.row(), TABLE_COLUMNS[item.column()][0], item.text())
            self.errors.setText("")
        except ValueError as exc:
            self.errors.setText(str(exc))
        self._refresh_table()

    def _refresh_table(self) -> None:
        self._loading = True
        self.table.setRowCount(len(self.model.rows))
        self.table.setVerticalHeaderLabels([str(r.seq) for r in self.model.rows])
        for i, r in enumerate(self.model.rows):
            for j, (col, _) in enumerate(TABLE_COLUMNS):
                v = getattr(r, col)
                it = QTableWidgetItem(f"{v:g}" if isinstance(v, float) else str(v))
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(i, j, it)
        self._loading = False
        self.info.setText(f"{len(self.model.rows)} plates")

    # -------------------------------------------------------------- create
    def create_experiment(self) -> int | None:
        errs = self.model.errors()
        if errs:
            self.errors.setText("\n".join(errs))
            return None
        try:
            exp = self.model.create(self.ctx.store)
        except Exception as exc:
            self.errors.setText(str(exc))
            return None
        self.go("run", experiment_db_id=exp)
        return exp

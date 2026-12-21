"""Region editor screen (build plan 8.3): spot circles on a captured plate image."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import tifffile
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)
from sqlalchemy import select

from colcount.analysis.layouts import GridLayout
from colcount.analysis.pipeline import fit_layout
from colcount.app.context import AppContext
from colcount.app.region_editor import LayoutLibrary, RegionEditor
from colcount.data.models import Experiment
from colcount.ui.common import ImageView, big_button
from colcount.ui.main_window import MainWindow, Screen

STEP_MM = 0.5


class RegionScreen(Screen):
    title = "Spot layout"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Experiment"))
        self.experiment = QComboBox()
        top.addWidget(self.experiment, 1)
        top.addWidget(QLabel("Template"))
        self.template = QComboBox()
        top.addWidget(self.template)
        load = QPushButton("Load image and fit")
        load.clicked.connect(lambda _checked=False: self.load_and_fit())
        top.addWidget(load)
        root.addLayout(top)

        self.view = ImageView()
        self.view.clicked.connect(self._clicked)
        root.addWidget(self.view, 1)

        spot_row = QHBoxLayout()
        self.selected = QLabel("no spot selected")
        spot_row.addWidget(self.selected)
        spot_row.addWidget(QLabel("dilution 10^-"))
        self.dilution = QSpinBox()
        # -1 is "use the plate's dilution"; 0 is a real, undiluted spot.
        self.dilution.setRange(-1, 12)
        self.dilution.setSpecialValueText("plate default")
        spot_row.addWidget(self.dilution)
        self.sample = QLineEdit()
        self.sample.setPlaceholderText("sample")
        spot_row.addWidget(self.sample, 1)
        apply_spot = QPushButton("Apply to spot")
        apply_spot.clicked.connect(self._apply_spot)
        spot_row.addWidget(apply_spot)
        for text, fn in (
            ("←", lambda: self.move_spot(-STEP_MM, 0)),
            ("→", lambda: self.move_spot(STEP_MM, 0)),
            ("↑", lambda: self.move_spot(0, -STEP_MM)),
            ("↓", lambda: self.move_spot(0, STEP_MM)),
            ("smaller", lambda: self.resize_spot(-1.0)),
            ("larger", lambda: self.resize_spot(1.0)),
        ):
            b = QPushButton(text)
            b.clicked.connect(fn)
            spot_row.addWidget(b)
        root.addLayout(spot_row)

        buttons = QHBoxLayout()
        for text, key, fn, colour in (
            ("Undo", "Ctrl+Z", self.undo, ""),
            ("Save as template", "", self._save_template, ""),
            ("Use for this experiment", "Ctrl+S", self.save_for_experiment, "#2e7d32"),
            ("Back", "Esc", lambda: self.go("home"), ""),
        ):
            b = big_button(text, key, colour)
            if key:
                b.setShortcut(key)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        root.addLayout(buttons)
        self.status = QLabel("")
        root.addWidget(self.status)
        self.editor: RegionEditor | None = None

    @property
    def library(self) -> LayoutLibrary:
        return LayoutLibrary(self.ctx.store.root)

    def enter(self, experiment_db_id: int | None = None, **_: Any) -> None:
        self.experiment.clear()
        with self.ctx.store.session() as s:
            for e in s.scalars(select(Experiment).order_by(Experiment.created.desc())):
                self.experiment.addItem(f"{e.project.project_id} {e.experiment_id}", e.id)
        if experiment_db_id is not None:
            self.experiment.setCurrentIndex(max(0, self.experiment.findData(experiment_db_id)))
        self.template.clear()
        self.template.addItems(self.library.names())
        self.status.setText("Pick an experiment with an imaged plate, then fit.")

    # ------------------------------------------------------------- fitting
    def _first_image(self, experiment_db_id: int) -> Path | None:
        with self.ctx.store.session() as s:
            e = s.get(Experiment, experiment_db_id)
            assert e is not None
            for spec in e.plates:
                for img in spec.images:
                    if img.primary:
                        return self.ctx.store.root / img.path
        return None

    def load_and_fit(self, layout: GridLayout | None = None) -> None:
        exp = self.experiment.currentData()
        if exp is None:
            return
        path = self._first_image(exp)
        if path is None:
            self.status.setText("This experiment has no image yet: image one plate first.")
            return
        stored = self.ctx.store.layout_definition(exp)
        base: GridLayout | None = layout
        if base is None and stored and stored.get("kind", "grid") == "grid":
            base = GridLayout.from_dict(stored)
        if base is None:
            chosen = self.library.get(self.template.currentText())
            if not isinstance(chosen, GridLayout):
                self.status.setText("This editor is for spot grids; pick a grid template.")
                return
            base = chosen
        image = tifffile.imread(path)
        fitted, center, um = fit_layout(image, base, calibration=self.ctx.calibration())
        self.editor = RegionEditor(fitted, center, um)
        self.view.set_image(image)
        self._refresh()
        self.status.setText(f"Fitted on {path.name}. Click a spot to select it.")

    # --------------------------------------------------------------- edit
    def _refresh(self) -> None:
        if self.editor is None:
            return
        circles = self.editor.circles_px()
        normal = [(x, y, 2 * r) for n, x, y, r in circles if n != self.editor.selected]
        chosen = [((x, y, 2 * r), "#00c853") for n, x, y, r in circles if n == self.editor.selected]
        self.view.set_markers(normal, colour="#1565c0", extra=chosen)
        if self.editor.selected is None:
            self.selected.setText("no spot selected (arrows move the whole grid)")
        else:
            s = next(s for s in self.editor.layout.spots() if s.name == self.editor.selected)
            self.selected.setText(
                f"{s.name}: {s.diameter_mm:.1f} mm at ({s.x_mm:+.1f}, {s.y_mm:+.1f}) mm"
            )
            self.dilution.setValue(s.dilution_exp if s.dilution_exp is not None else -1)
            self.sample.setText(s.sample)

    def _clicked(self, x: float, y: float) -> None:
        if self.editor is None:
            return
        self.editor.select_at(x, y)
        self._refresh()

    def move_spot(self, dx: float, dy: float) -> None:
        if self.editor is not None:
            self.editor.move(dx, dy)
            self._refresh()

    def resize_spot(self, d: float) -> None:
        if self.editor is not None and self.editor.selected is not None:
            self.editor.resize(d)
            self._refresh()

    def _apply_spot(self) -> None:
        if self.editor is None or self.editor.selected is None:
            return
        value = self.dilution.value()
        self.editor.set_spot(value if value >= 0 else None, self.sample.text())
        self._refresh()

    def undo(self) -> None:
        if self.editor is not None and self.editor.undo():
            self._refresh()

    # --------------------------------------------------------------- save
    def save_for_experiment(self) -> None:
        exp = self.experiment.currentData()
        if self.editor is None or exp is None:
            return
        self.ctx.store.set_layout(exp, self.editor.layout.to_dict(), self.ctx.operator)
        self.status.setText("Saved for this experiment; it is used from the next plate on.")

    def save_template(self, name: str) -> None:
        if self.editor is None:
            return
        self.library.save(GridLayout.from_dict({**self.editor.layout.to_dict(), "name": name}))
        self.template.clear()
        self.template.addItems(self.library.names())
        self.template.setCurrentText(name)
        self.status.setText(f"Saved template {name!r}")

    def _save_template(self) -> None:
        name, ok = QInputDialog.getText(self, "Save template", "Template name:")
        if ok and name.strip():
            try:
                self.save_template(name.strip())
            except ValueError as exc:
                QMessageBox.warning(self, "Save template", str(exc))

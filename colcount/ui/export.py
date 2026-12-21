"""Export screen: per-experiment CSV and COCO of corrected plates."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout
from sqlalchemy import select

from colcount.app.context import AppContext
from colcount.data.coco import export_coco
from colcount.data.models import Experiment
from colcount.ui.common import big_button
from colcount.ui.main_window import MainWindow, Screen


class ExportScreen(Screen):
    title = "Export"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Experiment"))
        self.experiment = QComboBox()
        row.addWidget(self.experiment, 1)
        root.addLayout(row)
        for text, fn in (
            ("Export CSV", self.export_csv),
            ("Export COCO (corrected plates)", self.export_coco),
        ):
            b = big_button(text)
            b.clicked.connect(fn)
            root.addWidget(b)
        self.result = QLabel("")
        self.result.setWordWrap(True)
        root.addWidget(self.result)
        root.addStretch(1)
        back = big_button("Back", "Esc")
        back.setShortcut("Esc")
        back.clicked.connect(lambda: self.go("home"))
        root.addWidget(back)
        self.last_path: Path | None = None

    def enter(self, **_: Any) -> None:
        self.experiment.clear()
        with self.ctx.store.session() as s:
            for e in s.scalars(select(Experiment).order_by(Experiment.created.desc())):
                self.experiment.addItem(f"{e.project.project_id} {e.experiment_id}", e.id)

    def export_csv(self) -> Path | None:
        exp = self.experiment.currentData()
        if exp is None:
            return None
        self.last_path = self.ctx.store.export_csv(exp)
        self.result.setText(f"Written: {self.last_path}")
        return self.last_path

    def export_coco(self) -> Path | None:
        exp = self.experiment.currentData()
        if exp is None:
            return None
        with self.ctx.store.session() as s:
            e = s.get(Experiment, exp)
            assert e is not None
            folder = self.ctx.store.experiment_dir(e)
            name = f"{e.project.project_id}_{e.experiment_id}_coco.json"
        path = folder / name
        data = export_coco(self.ctx.store, path, [exp])
        skipped = len(data["info"]["skipped"])
        self.last_path = path
        self.result.setText(f"Written: {path}\n{len(data['images'])} plates, "
                            f"{len(data['annotations'])} colonies, {skipped} skipped")  # fmt: skip
        return path

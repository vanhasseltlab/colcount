"""Home screen (build plan 5.8): status, operator, recent experiments, navigation."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from colcount.app.context import AppContext
from colcount.app.home import HomeStatus, home_status
from colcount.ui.common import big_button, set_level
from colcount.ui.main_window import MainWindow, Screen


class HomeScreen(Screen):
    title = "Home"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Operator:"))
        self.operator = QComboBox()
        self.operator.setMinimumWidth(200)
        self.operator.currentTextChanged.connect(self._operator_changed)
        top.addWidget(self.operator)
        add_user = QPushButton("Add user")
        add_user.clicked.connect(self._add_user)
        top.addWidget(add_user)
        deactivate = QPushButton("Deactivate user")
        deactivate.clicked.connect(self._deactivate_user)
        top.addWidget(deactivate)
        top.addStretch(1)
        root.addLayout(top)

        status_box = QGroupBox("Status")
        self.status_grid = QGridLayout(status_box)
        self.status_labels: dict[str, QLabel] = {}
        for row, name in enumerate(("camera", "controller", "calibration", "disk", "backup")):
            self.status_grid.addWidget(QLabel(name.capitalize()), row, 0)
            lab = QLabel("…")
            self.status_labels[name] = lab
            self.status_grid.addWidget(lab, row, 1)
        root.addWidget(status_box)

        recent_box = QGroupBox("Recent experiments")
        rl = QVBoxLayout(recent_box)
        self.recent = QListWidget()
        self.recent.setStyleSheet("font-size: 15px;")
        rl.addWidget(self.recent)
        self.resume_btn = QPushButton("Resume selected run")
        self.resume_btn.setMinimumHeight(40)
        self.resume_btn.clicked.connect(self._resume)
        rl.addWidget(self.resume_btn)
        root.addWidget(recent_box, 1)

        nav = QHBoxLayout()
        self.buttons = {
            "setup": big_button("New experiment", "N", "#1565c0"),
            "review": big_button("Review", "V"),
            "preview": big_button("Imaging setup", "I"),
            "regions": big_button("Spot layout", "G"),
            "calibration": big_button("Calibrate", "C"),
            "service": big_button("Service", "S"),
            "export": big_button("Export", "E"),
            "validation": big_button("Validation", "L"),
        }
        keys = {"setup": "N", "review": "V", "preview": "I", "regions": "G",
                "calibration": "C", "service": "S", "export": "E",
                "validation": "L"}  # fmt: skip
        for name, b in self.buttons.items():
            b.setShortcut(keys[name])
            b.clicked.connect(lambda _=False, n=name: self._open(n))
            nav.addWidget(b)
        root.addLayout(nav)

        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.refresh)
        self.status: HomeStatus | None = None

    # ----------------------------------------------------------- lifecycle
    def enter(self, **kwargs: Any) -> None:
        self._load_users()
        self.refresh()
        self.timer.start()

    def leave(self) -> None:
        self.timer.stop()

    def refresh(self) -> None:
        st = home_status(self.ctx.store, self.ctx.devices)
        self.status = st
        for item in st.items:
            lab = self.status_labels[item.name]
            lab.setText(item.text)
            set_level(lab, item.level)
        selected = self._selected_id()
        self.recent.clear()
        for r in st.recent:
            mark = "  ▶ resumable" if r.resumable else ""
            it = QListWidgetItem(
                f"{r.title}   {r.status}   {r.n_done}/{r.n_plates} plates   "
                f"{r.created:%Y-%m-%d %H:%M}{mark}"
            )
            it.setData(256, r.experiment_db_id)
            self.recent.addItem(it)
            if r.experiment_db_id == selected:
                self.recent.setCurrentItem(it)

    # -------------------------------------------------------------- users
    def _load_users(self) -> None:
        users = self.ctx.store.list_users()
        self.operator.blockSignals(True)
        self.operator.clear()
        self.operator.addItems(users)
        if self.ctx.operator in users:
            self.operator.setCurrentText(self.ctx.operator)
        elif users:
            self.ctx.operator = users[0]
        self.operator.blockSignals(False)

    def _operator_changed(self, name: str) -> None:
        self.ctx.operator = name

    def _add_user(self) -> None:
        name, ok = QInputDialog.getText(self, "Add user", "Name:")
        if ok and name.strip():
            try:
                self.ctx.operator = self.ctx.store.add_user(name.strip())
            except Exception as exc:
                QMessageBox.warning(self, "Add user", str(exc))
            self._load_users()

    def _deactivate_user(self) -> None:
        name = self.operator.currentText()
        if name and QMessageBox.question(self, "Deactivate", f"Deactivate {name}?") == (
            QMessageBox.StandardButton.Yes
        ):
            self.ctx.store.deactivate_user(name)
            self.ctx.operator = ""
            self._load_users()

    # --------------------------------------------------------- navigation
    def _selected_id(self) -> int | None:
        it = self.recent.currentItem()
        return int(it.data(256)) if it is not None else None

    def _open(self, name: str) -> None:
        if name == "setup" and not self.ctx.operator:
            QMessageBox.information(self, "Operator", "Add or choose an operator first.")
            return
        self.go(name)

    def _resume(self) -> None:
        exp = self._selected_id()
        if exp is None or self.status is None:
            return
        rec = next(r for r in self.status.recent if r.experiment_db_id == exp)
        if not rec.resumable:
            QMessageBox.information(self, "Resume", "This experiment has no run to resume.")
            return
        self.go("run", experiment_db_id=exp, resume=True)

"""Imaging setup / preview screen (build plan 7.3).

All light modes of one test plate side by side, per-mode exposure, gain and
top-light colour, the automatic count of each, and Save as profile.
"""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QVBoxLayout,
)

from colcount.acquisition.profile_library import ProfileLibrary
from colcount.app.context import AppContext
from colcount.app.preview import PreviewFrame, PreviewModel
from colcount.ui.common import ImageView, big_button
from colcount.ui.main_window import MainWindow, Screen

MODES = (("BL", "Backlight"), ("DF", "Darkfield"), ("TOP", "Top light"))


class ModePanel(QGroupBox):
    def __init__(self, mode: str, title: str) -> None:
        super().__init__(title)
        self.mode = mode
        lay = QVBoxLayout(self)
        self.use = QCheckBox("use in profile")
        self.use.setChecked(True)
        lay.addWidget(self.use)
        self.view = ImageView()
        lay.addWidget(self.view, 1)
        self.count = QLabel("–")
        self.count.setStyleSheet("font-size: 22px; font-weight: 600;")
        lay.addWidget(self.count)
        self.hint = QLabel("")
        lay.addWidget(self.hint)
        form = QFormLayout()
        self.exposure = QDoubleSpinBox()
        self.exposure.setRange(0.05, 1000.0)
        self.exposure.setSuffix(" ms")
        self.exposure.setDecimals(2)
        self.gain = QDoubleSpinBox()
        self.gain.setRange(0.0, 24.0)
        self.gain.setSuffix(" dB")
        form.addRow("Exposure", self.exposure)
        form.addRow("Gain", self.gain)
        self.colours = QComboBox()
        self.colours.addItems(["W", "R", "G", "B", "RG", "RGB"])
        if mode == "TOP":
            form.addRow("Colour", self.colours)
        lay.addLayout(form)

    def show_frame(self, f: PreviewFrame) -> None:
        self.view.set_image(f.image)
        self.view.set_markers([(c.x, c.y, c.diameter_px) for c in f.result.colonies])
        flags = f"  [{', '.join(f.result.flags)}]" if f.result.flags else ""
        self.count.setText(f"{f.result.count} colonies{flags}")
        self.hint.setText(f.exposure_hint)


class PreviewScreen(Screen):
    title = "Imaging setup"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Start from profile"))
        self.start_from = QComboBox()
        self.start_from.currentTextChanged.connect(self._load_profile)
        top.addWidget(self.start_from)
        self.count_type = QComboBox()
        self.count_type.addItems(["CFU", "PFU"])
        top.addWidget(QLabel("Count type"))
        top.addWidget(self.count_type)
        self.auto = QCheckBox("recount when a setting changes")
        self.auto.setChecked(True)
        top.addWidget(self.auto)
        top.addStretch(1)
        root.addLayout(top)
        panels = QHBoxLayout()
        self.panels = {m: ModePanel(m, t) for m, t in MODES}
        for p in self.panels.values():
            panels.addWidget(p)
            for w in (p.exposure, p.gain):
                w.valueChanged.connect(self._changed)
            p.colours.currentTextChanged.connect(self._changed)
        root.addLayout(panels, 1)
        self.status = QLabel("")
        root.addWidget(self.status)
        buttons = QHBoxLayout()
        cap = big_button("Capture all modes", "Space", "#1565c0")
        cap.setShortcut("Space")
        cap.clicked.connect(self.capture)
        save = big_button("Save as profile", "Ctrl+S", "#2e7d32")
        save.setShortcut("Ctrl+S")
        save.clicked.connect(self._save_dialog)
        back = big_button("Back", "Esc")
        back.setShortcut("Esc")
        back.clicked.connect(lambda: self.go("home"))
        for b in (cap, save, back):
            buttons.addWidget(b)
        root.addLayout(buttons)

        self.model: PreviewModel | None = None
        self._busy = False
        self._result: dict[str, PreviewFrame] | Exception | None = None
        self._lock = threading.Lock()
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(600)
        self._debounce.timeout.connect(self.capture)
        self._poll = QTimer(self)
        self._poll.setInterval(50)
        self._poll.timeout.connect(self._collect)
        self._loading = False

    @property
    def library(self) -> ProfileLibrary:
        return ProfileLibrary(self.ctx.store.root)

    def enter(self, **_: Any) -> None:
        self.start_from.blockSignals(True)
        self.start_from.clear()
        self.start_from.addItems(self.library.names())
        self.start_from.blockSignals(False)
        self._load_profile(self.start_from.currentText())
        self._poll.start()

    def leave(self) -> None:
        self._poll.stop()
        self._debounce.stop()

    def _load_profile(self, name: str) -> None:
        if not name:
            return
        d = self.ctx.devices
        self.model = PreviewModel.from_profile(
            self.library.get(name), d.camera, d.controller, self.count_type.currentText(),
            self.ctx.calibration(),
        )  # fmt: skip
        self._loading = True
        for mode, p in self.panels.items():
            s = self.model.settings[mode]
            p.exposure.setValue(s.exposure_us / 1000)
            p.gain.setValue(s.gain_db)
            p.colours.setCurrentText(s.colours)
            p.use.setChecked(mode in self.model.enabled)
        self._loading = False

    def _sync(self) -> PreviewModel:
        assert self.model is not None
        self.model.count_type = self.count_type.currentText()
        for mode, p in self.panels.items():
            self.model.set(mode, p.exposure.value() * 1000, p.gain.value(), p.colours.currentText())
        self.model.enabled = {m for m, p in self.panels.items() if p.use.isChecked()}
        return self.model

    def _changed(self, *_: object) -> None:
        if not self._loading and self.auto.isChecked():
            self._debounce.start()

    def capture(self) -> None:
        """Capture all modes in a background thread; results show when done."""
        if self._busy or self.model is None:
            return
        model = self._sync()
        self._busy = True
        self.status.setText("Capturing and counting…")

        def work() -> None:
            try:
                res: dict[str, PreviewFrame] | Exception = model.capture_all(MODE_ORDER_ALL)
            except Exception as exc:
                res = exc
            with self._lock:
                self._result = res

        threading.Thread(target=work, name="preview", daemon=True).start()

    def _collect(self) -> None:
        with self._lock:
            res, self._result = self._result, None
        if res is None:
            return
        self._busy = False
        if isinstance(res, Exception):
            self.status.setText(f"Capture failed: {res}")
            return
        for mode, f in res.items():
            self.panels[mode].show_frame(f)
        self.status.setText("Done. Untick modes you do not want, then Save as profile.")

    def save_profile(self, name: str) -> None:
        profile = self._sync().profile(name)
        self.library.save(profile)
        self.ctx.store.log_event("profile_saved", details=profile.to_dict())
        self.status.setText(f"Saved profile {name!r}")

    def _save_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "Save profile", "Profile name:")
        if ok and name.strip():
            try:
                self.save_profile(name)
            except Exception as exc:
                QMessageBox.warning(self, "Save profile", str(exc))


MODE_ORDER_ALL = tuple(m for m, _ in MODES)

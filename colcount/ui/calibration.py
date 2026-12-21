"""Calibration screen (build plan 3.8): focus aid, levelling, scale check, flat field."""

from __future__ import annotations

import contextlib
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QVBoxLayout,
)

from colcount.app.calibration_session import (
    CalibrationCheck,
    capture_flat_field,
    check_image,
    grab_in_mode,
    save_calibration,
)
from colcount.app.context import AppContext
from colcount.calibration.focus import focus_score
from colcount.ui.common import LIVE_LEVELS, ImageView, big_button, set_level
from colcount.ui.main_window import MainWindow, Screen

CHECK_EXPOSURE_US = 5000.0


class CalibrationScreen(Screen):
    title = "Calibration"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QHBoxLayout(self)
        left = QVBoxLayout()
        self.view = ImageView()
        left.addWidget(self.view, 1)
        self.focus_label = QLabel("Focus: –")
        self.focus_label.setStyleSheet("font-size: 28px; font-weight: 700;")
        left.addWidget(self.focus_label)
        root.addLayout(left, 2)

        right = QVBoxLayout()
        lev = QGroupBox("Levelling and scale")
        g = QGridLayout(lev)
        self.ind: dict[str, QLabel] = {}
        for row, (key, text) in enumerate(
            (
                ("tilt_x", "Tilt left/right"),
                ("tilt_y", "Tilt front/back"),
                ("rotation", "Rotation"),
                ("scale", "Scale bar (30 mm)"),
            )
        ):
            g.addWidget(QLabel(text), row, 0)
            lab = QLabel("–")
            self.ind[key] = lab
            g.addWidget(lab, row, 1)
        right.addWidget(lev)
        self.messages = QLabel("")
        self.messages.setWordWrap(True)
        right.addWidget(self.messages)
        for text, fn in (
            ("Check (backlight frame)", self.check),
            ("Save calibration", self.save),
            ("Capture flat field (blank plate in)", self.flat_field),
        ):
            b = big_button(text)
            b.clicked.connect(fn)
            right.addWidget(b)
        right.addWidget(QLabel("History"))
        self.history = QListWidget()
        right.addWidget(self.history, 1)
        back = big_button("Back", "Esc")
        back.setShortcut("Esc")
        back.clicked.connect(lambda: self.go("home"))
        right.addWidget(back)
        root.addLayout(right, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.tick)
        self._serial = 0
        self.last_frame: NDArray[np.uint16] | None = None
        self.last_check: CalibrationCheck | None = None

    def enter(self, **_: Any) -> None:
        self.ctx.devices.controller.set_mode("BL")
        self.ctx.devices.camera.configure(CHECK_EXPOSURE_US, 0.0)
        self.ctx.live.start()
        self.timer.start()
        self._history()

    def leave(self) -> None:
        self.timer.stop()
        self.ctx.live.stop()
        with contextlib.suppress(Exception):
            self.ctx.devices.controller.set_mode("OFF")

    def tick(self) -> None:
        serial, frame = self.ctx.live.latest(self._serial)
        if frame is None:
            return
        self._serial = serial
        self.view.set_image(frame, scale=self.ctx.live.binning, levels=LIVE_LEVELS)
        score = focus_score(frame)
        ref = self.ctx.calibration()
        rel = ""
        if ref and ref.focus_reference:
            rel = "  (live, binned)"
        self.focus_label.setText(f"Focus: {score:.1f}{rel}")

    def _grab(self) -> NDArray[np.uint16]:
        with self.ctx.live.paused():
            img = grab_in_mode(self.ctx.devices.camera, self.ctx.devices.controller, "BL",
                               CHECK_EXPOSURE_US)  # fmt: skip
            self.ctx.devices.controller.set_mode("BL")  # keep the light on for the live view
        return np.rint(img).astype(np.uint16)

    def check(self) -> CalibrationCheck:
        img = self._grab()
        self.last_frame = img
        c = check_image(img, self.ctx.calibration())
        self.last_check = c
        if c.indicators is not None:
            for key, value, status in (
                ("tilt_x", c.tilt_x_deg, c.indicators.tilt_x),
                ("tilt_y", c.tilt_y_deg, c.indicators.tilt_y),
                ("rotation", c.rotation_deg, c.indicators.rotation),
            ):
                self.ind[key].setText(f"{value:+.2f}°  {status}")
                set_level(self.ind[key], "ok" if status == "ok" else "warn")
            ok = c.scale_bar_mm is not None and abs(c.scale_bar_mm - 30) <= 0.3
            self.ind["scale"].setText(f"{c.scale_bar_mm:.2f} mm  ({c.um_per_px:.2f} µm/px)")
            set_level(self.ind["scale"], "ok" if ok else "warn")
        self.messages.setText("\n".join(c.messages) or "All checks passed.")
        self.view.set_image(img)
        self.view.set_markers([(x, y, 60.0) for x, y in c.fiducials_px], colour="#00c853")
        return c

    def save(self) -> None:
        img = self.last_frame if self.last_frame is not None else self._grab()
        try:
            rec = save_calibration(self.ctx.store, img, self.ctx.device_id)
        except Exception as exc:
            QMessageBox.warning(self, "Calibration", f"Not saved: {exc}")
            return
        self.messages.setText(f"Saved: {rec.um_per_px:.3f} µm/px")
        self._history()

    def flat_field(self) -> None:
        with self.ctx.live.paused():
            ff = capture_flat_field(
                self.ctx.store,
                self.ctx.devices.camera,
                self.ctx.devices.controller,
                {"BL": CHECK_EXPOSURE_US},
            )
            self.ctx.devices.controller.set_mode("BL")
        img = self.last_frame if self.last_frame is not None else self._grab()
        try:
            save_calibration(self.ctx.store, img, self.ctx.device_id, flat_fields=ff)
        except Exception as exc:
            QMessageBox.warning(self, "Flat field", f"Flat field saved, calibration not: {exc}")
        self.messages.setText("Flat field captured for BL")
        self._history()

    def _history(self) -> None:
        self.history.clear()
        for rec in reversed(self.ctx.store.calibrations()):
            ff = ", ".join(rec.flat_fields) or "no flat field"
            self.history.addItem(f"{rec.created:%Y-%m-%d %H:%M}  {rec.um_per_px:.3f} µm/px  {ff}")

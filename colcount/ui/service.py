"""Service screen (build plan 1.7): lights, flip, drawer, live view, raw capture."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import tifffile
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from colcount.app.context import AppContext
from colcount.app.selftest import paths_info, run_selftest
from colcount.ui.common import LIVE_LEVELS, ImageView, big_button, set_level
from colcount.ui.main_window import MainWindow, Screen

LIGHTS = (("Off", "OFF", "W"), ("Backlight", "BL", "W"), ("Darkfield", "DF", "W"),
          ("Top white", "TOP", "W"), ("Top red", "TOP", "R"), ("Top green", "TOP", "G"),
          ("Top blue", "TOP", "B"))  # fmt: skip


class ServiceScreen(Screen):
    title = "Service"

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__(ctx, window)
        root = QHBoxLayout(self)
        self.view = ImageView()
        root.addWidget(self.view, 2)
        side = QVBoxLayout()

        lights = QGroupBox("Lights")
        lg = QGridLayout(lights)
        self.light_buttons: dict[str, QPushButton] = {}
        for i, (text, mode, colours) in enumerate(LIGHTS):
            b = QPushButton(text)
            b.setMinimumHeight(44)
            b.clicked.connect(lambda _=False, m=mode, c=colours: self.set_light(m, c))
            self.light_buttons[f"{mode} {colours}" if mode == "TOP" else mode] = b
            lg.addWidget(b, i // 2, i % 2)
        side.addWidget(lights)

        cam = QGroupBox("Camera")
        cf = QFormLayout(cam)
        self.exposure = QSlider(Qt.Orientation.Horizontal)
        self.exposure.setRange(1, 200)  # x 0.5 ms
        self.exposure.setValue(10)
        self.gain = QSlider(Qt.Orientation.Horizontal)
        self.gain.setRange(0, 24)
        self.cam_label = QLabel("")
        for s in (self.exposure, self.gain):
            s.valueChanged.connect(self._camera_changed)
        cf.addRow("Exposure", self.exposure)
        cf.addRow("Gain", self.gain)
        cf.addRow(self.cam_label)
        side.addWidget(cam)

        flip = QGroupBox("Flip")
        fl = QHBoxLayout(flip)
        for text, fn in (
            ("LIGHT (0°)", lambda: self.flip(0)),
            ("BLACK (180°)", lambda: self.flip(180)),
            ("FLIPTEST", self.flip_test),
        ):
            b = QPushButton(text)
            b.setMinimumHeight(44)
            b.clicked.connect(fn)
            fl.addWidget(b)
        side.addWidget(flip)

        self.drawer = QLabel("Drawer: ?")
        self.drawer.setStyleSheet("font-size: 20px;")
        side.addWidget(self.drawer)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        side.addWidget(self.info)
        raw = big_button("Capture raw frame to file")
        raw.clicked.connect(self.capture_raw)
        side.addWidget(raw)

        paths = QGroupBox("Paths and self test")
        pl = QVBoxLayout(paths)
        self.paths_label = QLabel("")
        self.paths_label.setWordWrap(True)
        self.paths_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pl.addWidget(self.paths_label)
        self.selftest_label = QLabel("")
        self.selftest_label.setWordWrap(True)
        test = big_button("Run self test")
        test.clicked.connect(self.run_self_test)
        pl.addWidget(test)
        pl.addWidget(self.selftest_label)
        side.addWidget(paths)
        side.addStretch(1)
        back = big_button("Back", "Esc")
        back.setShortcut("Esc")
        back.clicked.connect(lambda: self.go("home"))
        side.addWidget(back)
        root.addLayout(side, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        self._serial = 0
        self._unsub: Any = None
        self._drawer_state = "?"
        self.last_raw: Path | None = None

    def enter(self, **_: Any) -> None:
        dev = self.ctx.devices
        try:
            fw = dev.controller.firmware_version()
            ci = dev.camera.info()
            self.info.setText(
                f"Controller: {fw.raw if hasattr(fw, 'raw') else fw}\n"
                f"Camera: {ci.model} {ci.serial}, {ci.width}×{ci.height}"
            )
        except Exception as exc:
            self.info.setText(f"device info: {exc}")
        self._unsub = dev.controller.on_drawer(self._drawer_event)
        st = dev.controller.status()
        self._drawer_state = "closed" if st.drawer_closed else "open"
        self._camera_changed()
        self.show_paths()
        self.ctx.live.start()
        self.timer.start()

    def leave(self) -> None:
        self.timer.stop()
        self.ctx.live.stop()
        if self._unsub:
            self._unsub()
            self._unsub = None
        with contextlib.suppress(Exception):
            self.ctx.devices.controller.set_mode("OFF")

    def _drawer_event(self, state: str) -> None:  # controller thread: just store it
        self._drawer_state = state.lower()

    def tick(self) -> None:
        serial, frame = self.ctx.live.latest(self._serial)
        if frame is not None:
            self._serial = serial
            self.view.set_image(frame, scale=self.ctx.live.binning, levels=LIVE_LEVELS)
        self.drawer.setText(f"Drawer: {self._drawer_state}")
        set_level(self.drawer, "ok" if self._drawer_state == "closed" else "warn")

    def _camera_changed(self) -> None:
        exp_us = self.exposure.value() * 500.0
        gain = float(self.gain.value())
        try:
            self.ctx.devices.camera.configure(exp_us, gain)
            self.cam_label.setText(f"{exp_us / 1000:.1f} ms, {gain:.0f} dB")
        except Exception as exc:
            self.cam_label.setText(str(exc))

    def set_light(self, mode: str, colours: str = "W") -> None:
        try:
            self.ctx.devices.controller.set_mode(mode, colours)
            self.info.setText(f"Light: {mode} {colours if mode == 'TOP' else ''}".strip())
        except Exception as exc:
            self.info.setText(f"light: {exc}")

    def flip(self, pos: int) -> None:
        try:
            self.ctx.devices.controller.flip(pos)
        except Exception as exc:
            self.info.setText(f"flip: {exc}")

    def flip_test(self) -> None:
        try:
            self.ctx.devices.controller.flip_test(5)
            self.info.setText("FLIPTEST done")
        except Exception as exc:
            self.info.setText(f"fliptest: {exc}")

    def show_paths(self) -> str:
        """Where the data, the settings and the crash logs are (build plan 10.2)."""
        text = "\n".join(f"{name}: {path}" for name, path in paths_info(self.ctx.settings))
        self.paths_label.setText(text)
        return text

    def run_self_test(self) -> bool:
        """The app's own settings and devices, so nothing is opened twice."""
        self.selftest_label.setText("Running the self test…")
        set_level(self.selftest_label, "warn")
        QApplication.processEvents()  # it runs here, so let the label show first
        ok, checks = run_selftest(
            self.ctx.settings.data_root,
            echo=False,
            settings=self.ctx.settings,
            devices=self.ctx.devices,
        )
        self.selftest_label.setText("\n".join(c.line() for c in checks))
        set_level(self.selftest_label, "ok" if ok else "error")
        return ok

    def capture_raw(self) -> Path:
        with self.ctx.live.paused():
            img = self.ctx.devices.camera.grab()
        folder = self.ctx.store.root / "service"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"raw_{datetime.now(UTC):%Y%m%dT%H%M%S_%f}Z.tiff"
        tifffile.imwrite(path, img, compression="zlib")
        self.last_raw = path
        self.info.setText(f"Saved {path.name}")
        return path

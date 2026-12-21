"""Main window: simulation banner and a stack of screens (architecture §3.6)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QLabel, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from colcount.app.context import AppContext
from colcount.version import get_version

log = logging.getLogger(__name__)


class Screen(QWidget):
    """A screen: ``enter`` when shown (with arguments), ``leave`` when another is shown."""

    title = ""

    def __init__(self, ctx: AppContext, window: MainWindow) -> None:
        super().__init__()
        self.ctx = ctx
        self.window_ = window

    def enter(self, **kwargs: Any) -> None:
        pass

    def leave(self) -> None:
        pass

    def go(self, name: str, **kwargs: Any) -> None:
        self.window_.show_screen(name, **kwargs)


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        from colcount.ui.calibration import CalibrationScreen
        from colcount.ui.export import ExportScreen
        from colcount.ui.home import HomeScreen
        from colcount.ui.preview import PreviewScreen
        from colcount.ui.regions import RegionScreen
        from colcount.ui.review import ReviewScreen
        from colcount.ui.run import RunScreen
        from colcount.ui.service import ServiceScreen
        from colcount.ui.setup import SetupScreen
        from colcount.ui.validation import ValidationScreen

        self.ctx = ctx
        self.setWindowTitle(f"colcount {get_version()}")
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        self.banner = QLabel(ctx.devices.banner or "")
        self.banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.banner.setStyleSheet(
            "background: #ef6c00; color: white; font-weight: 600; padding: 4px;"
        )
        self.banner.setVisible(bool(ctx.devices.banner))
        lay.addWidget(self.banner)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)
        self.setCentralWidget(central)

        self.screens: dict[str, Screen] = {}
        for name, cls in (
            ("home", HomeScreen),
            ("setup", SetupScreen),
            ("run", RunScreen),
            ("review", ReviewScreen),
            ("calibration", CalibrationScreen),
            ("preview", PreviewScreen),
            ("regions", RegionScreen),
            ("service", ServiceScreen),
            ("export", ExportScreen),
            ("validation", ValidationScreen),
        ):
            screen = cls(ctx, self)
            self.screens[name] = screen
            self.stack.addWidget(screen)
        self.current: Screen | None = None
        self.show_screen("home")

    def show_screen(self, name: str, **kwargs: Any) -> Screen:
        if self.current is not None:
            self.current.leave()
        screen = self.screens[name]
        self.stack.setCurrentWidget(screen)
        self.current = screen
        log.info("screen %s", name)
        screen.enter(**kwargs)
        return screen

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.current is not None:
            self.current.leave()
        super().closeEvent(event)


def crash_box(path: Path, exc: BaseException) -> None:
    """Tell the operator where the crash log is; the run data on disk is intact."""
    from PySide6.QtWidgets import QMessageBox

    QMessageBox.critical(
        None,
        "colcount stopped",
        f"Something went wrong: {type(exc).__name__}: {exc}\n\n"
        f"The details are in\n{path}\n\n"
        "Images and counts already saved are safe. Restart colcount; "
        "if it keeps happening, send that file to the maintainer.",
    )


def run_app(fullscreen: bool = False, ctx: AppContext | None = None) -> int:
    """Start the desktop app (``colcount gui``)."""
    import sys

    from PySide6.QtWidgets import QApplication

    from colcount.app.crash import install_excepthook
    from colcount.app.logging_setup import setup_logging
    from colcount.app.settings import load_settings

    app = QApplication.instance() or QApplication(sys.argv)
    if ctx is None:
        settings = load_settings()
        setup_logging(settings.data_root, settings.logging)
        install_excepthook(settings.data_root, show=crash_box)
        ctx = AppContext.create(settings)
    win = MainWindow(ctx)
    win.resize(1400, 900)
    if fullscreen:
        win.showFullScreen()
    else:
        win.show()
    try:
        return int(app.exec())
    finally:
        ctx.close()

"""Render the screenshots used by ``docs/manual.md`` (build plan 10.4).

Run it after a UI change so the manual keeps up with the app::

    uv run python scripts/make_screenshots.py

It builds a throw-away data root with one small experiment, opens every
screen on Qt's offscreen platform with the simulators, and writes a PNG per
screen into ``docs/images``. Nothing touches the real data root.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


from colcount.analysis.pipeline import analyze
from colcount.app.context import AppContext
from colcount.app.settings import PathsSettings, Settings
from colcount.data.plate_table import ConditionSet, DrugSpec, build_plate_table
from colcount.data.store import CaptureInfo, DataStore, ExperimentMeta
from colcount.devices.manager import Devices
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController
from colcount.devices.synth import generate

DOCS_IMAGES = Path(__file__).resolve().parent.parent / "docs" / "images"
#: Screens to shoot, in the order the manual walks through them.
SCREENS = ("home", "setup", "run", "review", "calibration", "service", "export", "validation")
WIDTH, HEIGHT = 1400, 900


def example_data(root: Path) -> tuple[DataStore, int]:
    """One experiment with a handful of counted plates, so screens are not empty."""
    store = DataStore(root)
    store.add_user("Ana")
    rows = build_plate_table(ConditionSet([DrugSpec("COL", [0, 1, 2])], [0], [3, 4]))
    when = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
    exp = store.create_experiment(ExperimentMeta("CH01", "E1", "Ana"), rows, created=when)
    for spec in store.plate_specs(exp)[:4]:
        synth = generate(n_colonies=40 + 20 * spec.seq, seed=spec.seq)
        result = analyze(synth.image)
        ids = store.save_capture(
            spec.id, {"BL": synth.image}, CaptureInfo(5000, 0, captured_at=when)
        )
        # One plate carries a flag, so the review screen has something to show.
        flags = list(result.flags) or (["merged"] if spec.seq == 2 else [])
        store.record_count(
            ids[0],
            result.count,
            flags,
            result.algorithm_version,
            result.params_hash,
            created=when,
            colonies=[(c.x, c.y, c.diameter_px) for c in result.colonies],
        )
    return store, exp


def _has_result(screen: object) -> Callable[[], bool]:
    """True once the run screen shows a counted plate."""
    return lambda: bool(screen.result_view.marker_count())  # type: ignore[attr-defined]


def settle(app: object, seconds: float = 1.0, until: object = None) -> None:
    """Let Qt and the run thread catch up, up to ``seconds``."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()  # type: ignore[attr-defined]
        if until is not None and until():  # type: ignore[operator]
            app.processEvents()  # type: ignore[attr-defined]
            return
        time.sleep(0.02)


def shoot(out: Path = DOCS_IMAGES) -> list[Path]:
    from PySide6.QtWidgets import QApplication

    from colcount.ui.main_window import MainWindow

    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="colcount-shots-") as tmp:
        root = Path(tmp)
        store, exp = example_data(root)
        ctrl = SimController(flip_time_scale=0.0)
        cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False)
        ctrl.open()
        cam.open()
        settings = Settings(paths=PathsSettings(str(root)))
        ctx = AppContext(
            settings, store, Devices(cam, ctrl, True, True), "Ana", analysis_processes=0
        )
        app = QApplication.instance() or QApplication(sys.argv)
        win = MainWindow(ctx)
        win.resize(WIDTH, HEIGHT)
        win.show()
        try:
            for name in SCREENS:
                kwargs = {"experiment_db_id": exp} if name in ("run", "validation") else {}
                screen = win.show_screen(name, **kwargs)
                if name == "setup":  # show a built plate table, not an empty one
                    screen._build()
                settle(app)
                if name == "run":  # image one simulated plate, so the views hold a result
                    screen.simulate_plate(120)
                    settle(app, seconds=60.0, until=_has_result(screen))
                    if not _has_result(screen)():
                        raise RuntimeError("the simulated plate was never counted")
                path = out / f"{name}.png"
                win.grab().save(str(path), "PNG")
                written.append(path)
                print(f"wrote {path}")
            win.show_screen("home")
        finally:
            win.close()
            ctx.close()
    return written


if __name__ == "__main__":
    shoot()

"""Build plan 1.7, 3.8, 5.5, 5.6, 5.8, 6.1/6.2 (Sim): every screen works with the simulators."""

from __future__ import annotations

from pathlib import Path

import tifffile
from PySide6.QtWidgets import QPushButton
from pytestqt.qtbot import QtBot

from colcount.app.context import AppContext
from colcount.app.region_editor import LayoutLibrary
from colcount.app.run_controller import RunState
from colcount.devices import synth
from colcount.ui.main_window import MainWindow

S = RunState


def window(qtbot: QtBot, ctx: AppContext) -> MainWindow:
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    w.show()
    return w


def test_home_shows_status_and_banner(qtbot: QtBot, ctx: AppContext) -> None:
    from colcount.ui.home import HomeScreen

    w = window(qtbot, ctx)
    home = w.screens["home"]
    assert isinstance(home, HomeScreen)
    assert w.banner.isVisible() and "simulat" in w.banner.text().lower()
    assert home.status_labels["camera"].text() == "simulated"
    assert home.status_labels["calibration"].text() == "never calibrated"
    assert home.operator.currentText() == "Ana"
    for name in ("service", "calibration", "review", "export", "home"):
        w.show_screen(name)
        assert w.current is w.screens[name]


def test_setup_to_run_to_review_to_export(qtbot: QtBot, ctx: AppContext) -> None:
    from colcount.ui.export import ExportScreen
    from colcount.ui.review import ReviewScreen
    from colcount.ui.run import RunScreen
    from colcount.ui.setup import SetupScreen

    w = window(qtbot, ctx)
    setup = w.show_screen("setup")
    assert isinstance(setup, SetupScreen)
    setup.meta_edits["project_id"].setText("CH01")
    setup.drugs.setPlainText("COL: 0 1")
    setup.times.setText("0")
    setup.dilutions.setText("3")
    setup._build()
    assert setup.table.rowCount() == 2
    exp = setup.create_experiment()
    assert exp is not None

    run = w.current
    assert isinstance(run, RunScreen) and run.session is not None
    qtbot.waitUntil(lambda: run.snap.state == S.READY, timeout=10_000)
    assert "Plate 1" in run.next_label.text()
    run.simulate_plate(50)
    qtbot.waitUntil(lambda: run.snap.seq == 2 and run.snap.state == S.READY, timeout=60_000)
    assert run.count_label.text() == "Last plate: 50 colonies"
    assert run.result_view.marker_count() == 50
    # The button itself: Qt sends clicked(bool), which must not become the
    # colony count (that used to put an empty plate in).
    run.sim_btn.click()
    qtbot.waitUntil(lambda: run.snap.state == S.DONE, timeout=60_000)
    counted = int(run.count_label.text().split(":")[1].split()[0])
    assert counted > 0  # the button used to hand the plate a count of 0
    assert run.progress.value() == 2
    assert "done" in run.next_label.text().lower()

    review = w.show_screen("review", experiment_db_id=exp)
    assert isinstance(review, ReviewScreen) and run.session is None  # run stopped on leave
    review.mode.setCurrentText("all")
    review.apply_filter()
    assert review.queue is not None and len(review.queue) == 2
    assert review.edit is not None and review.edit.point_count == 50
    c = review.edit.points[0]
    review._clicked(c.x, c.y)
    review._clicked(10.0, 10.0)
    review.comment.setText("checked")
    review.save_and_next()
    assert len(review.queue) == 1  # unreviewed only: plate 1 left the queue
    row = ctx.store.export_rows(exp)[0]
    assert (row.auto_count, row.final_count, row.reviewed_by) == (50, 50, "Ana")

    export = w.show_screen("export")
    assert isinstance(export, ExportScreen)
    csv_path = export.export_csv()
    coco_path = export.export_coco()
    assert csv_path is not None and csv_path.exists() and coco_path is not None
    assert "1 plates, 50 colonies" in export.result.text()


def test_run_blocked_skip_and_every_plate_review(qtbot: QtBot, ctx: AppContext) -> None:
    from colcount.app.setup_model import SetupModel
    from colcount.ui.run import RunScreen

    m = SetupModel.from_last(ctx.store, "Ana")
    m.meta["project_id"] = "P"
    m.build({"COL": "0 1"}, "0", "3")
    m.review_mode = "every_plate"
    exp = m.create(ctx.store)
    w = window(qtbot, ctx)
    run = w.show_screen("run", experiment_db_id=exp)
    assert isinstance(run, RunScreen)
    cam = ctx.devices.camera
    cam.set_plate(synth.PlateSpec(n_colonies=0, draw_plate=False))  # type: ignore[attr-defined]
    run.capture_now()
    qtbot.waitUntil(lambda: run.snap.state == S.BLOCKED, timeout=60_000)
    assert not run.accept_btn.isEnabled() and run.retake_btn.isEnabled()
    assert "no_plate" in run.state_label.text()
    run.skip("no plate")
    qtbot.waitUntil(lambda: run.snap.seq == 2 and run.snap.state == S.READY, timeout=10_000)
    run.simulate_plate(30)
    qtbot.waitUntil(lambda: run.snap.state == S.SHOW_RESULT, timeout=60_000)
    qtbot.waitUntil(lambda: run.edit is not None, timeout=5_000)
    assert run.accept_btn.isEnabled()
    run._result_clicked(5.0, 5.0)
    assert "31 colonies (edited)" in run.count_label.text()
    run._undo()
    run._result_clicked(6.0, 6.0)
    run.accept()
    qtbot.waitUntil(lambda: run.snap.state == S.DONE, timeout=10_000)
    rows = ctx.store.export_rows(exp)
    assert [r.status for r in rows] == ["skipped", "imaged"]
    assert (rows[1].auto_count, rows[1].final_count) == (30, 31)


def test_service_screen(qtbot: QtBot, ctx: AppContext) -> None:
    from colcount.ui.service import ServiceScreen

    w = window(qtbot, ctx)
    svc = w.show_screen("service")
    assert isinstance(svc, ServiceScreen)
    svc.set_light("BL")
    assert ctx.devices.controller.light_mode == "BL"  # type: ignore[attr-defined]
    svc.set_light("TOP", "R")
    assert ctx.devices.controller.light_mode == "TOP R"  # type: ignore[attr-defined]
    svc.flip(180)
    svc.flip(0)
    svc.flip_test()
    assert "FLIPTEST done" in svc.info.text()
    svc.exposure.setValue(20)
    assert ctx.devices.camera.exposure_us == 10_000  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: svc.view.scene().sceneRect().width() > 0, timeout=5_000)
    ctx.devices.controller.set_drawer(True)  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: svc.drawer.text() == "Drawer: closed", timeout=5_000)
    path = svc.capture_raw()
    assert tifffile.imread(path).shape == synth.IMAGE_SHAPE
    w.show_screen("home")
    assert ctx.devices.controller.light_mode == "OFF"  # type: ignore[attr-defined]


def test_calibration_screen(qtbot: QtBot, ctx: AppContext) -> None:
    from colcount.ui.calibration import CalibrationScreen

    w = window(qtbot, ctx)
    cal = w.show_screen("calibration")
    assert isinstance(cal, CalibrationScreen)
    c = cal.check()
    assert c.ok, c.messages
    assert "+0.0" in cal.ind["tilt_x"].text() or "-0.0" in cal.ind["tilt_x"].text()
    cal.save()
    assert ctx.store.latest_calibration() is not None
    assert cal.history.count() == 1
    w.show_screen("home")
    home = w.screens["home"]
    assert home.status_labels["calibration"].text().startswith("calibrated")  # type: ignore[attr-defined]


def test_cli_has_gui_command(tmp_path: Path) -> None:
    from colcount.app.cli import build_parser

    args = build_parser().parse_args(["gui", "--fullscreen"])
    assert args.command == "gui" and args.fullscreen


def test_preview_screen_saves_profile_used_in_setup(qtbot: QtBot, ctx: AppContext) -> None:
    """Build plan 7.3: capture all modes, tune, save as profile; Setup offers it."""
    from colcount.ui.preview import PreviewScreen
    from colcount.ui.setup import SetupScreen

    ctx.devices.camera.set_plate(synth.PlateSpec(n_colonies=45, seed=9))  # type: ignore[attr-defined]
    w = window(qtbot, ctx)
    pv = w.show_screen("preview")
    assert isinstance(pv, PreviewScreen)
    pv.auto.setChecked(False)
    pv.capture()
    qtbot.waitUntil(lambda: not pv._busy, timeout=60_000)
    assert [p.count.text() for p in pv.panels.values()] == ["45 colonies"] * 3
    assert pv.panels["BL"].use.isChecked() and not pv.panels["DF"].use.isChecked()
    pv.panels["DF"].use.setChecked(True)
    pv.panels["DF"].gain.setValue(3.0)
    pv.save_profile("opaque test")
    w.show_screen("home")
    setup = w.show_screen("setup")
    assert isinstance(setup, SetupScreen)
    names = [setup.profile.itemText(i) for i in range(setup.profile.count())]
    assert "opaque test" in names
    setup.profile.setCurrentText("opaque test")
    assert [(m.mode, m.gain_db) for m in setup.model.profile.modes] == [("BL", 0.0), ("DF", 3.0)]


def test_region_editor_screen(qtbot: QtBot, ctx: AppContext) -> None:
    """Build plan 8.3: fit the grid on an imaged plate, move a spot, save."""
    import numpy as np

    from colcount.analysis.layouts import GridLayout
    from colcount.data.plate_table import PlateRow, number_rows
    from colcount.data.store import CaptureInfo, ExperimentMeta
    from colcount.ui.regions import RegionScreen

    grid = GridLayout("4 x 6", 4, 6, spot_diameter_mm=8.0)
    spots = tuple((s.x_mm, s.y_mm, 8.0, 6) for s in grid.spots())
    image = synth.generate(
        synth.PlateSpec(spots_mm=spots, colony_diameter_mm=0.8, min_gap_mm=0.15, seed=4)
    ).image
    store = ctx.store
    exp = store.create_experiment(
        ExperimentMeta("P", "SPOT", "Ana", layout="grid"),
        number_rows([PlateRow("phage", 0.0, 0.0, 0)]),
        layout=grid.to_dict(),
    )
    spec = store.plate_specs(exp)[0]
    store.save_capture(spec.id, {"BL": np.asarray(image)}, CaptureInfo(5000, 0))

    w = window(qtbot, ctx)
    screen = w.show_screen("regions", experiment_db_id=exp)
    assert isinstance(screen, RegionScreen)
    # Press the real button: Qt sends clicked(bool), which must not be taken
    # for a layout (that used to raise inside the fit).
    button = next(
        b for b in screen.findChildren(QPushButton) if b.text().startswith("Load image and fit")
    )
    button.click()
    assert screen.editor is not None
    assert screen.view.marker_count() == 24
    name, x, y, _r = screen.editor.circles_px()[0]
    screen._clicked(x, y)
    assert screen.editor.selected == name
    screen.move_spot(1.0, 0.0)
    screen.resize_spot(1.0)
    # 0 is a real dilution exponent, not "use the plate's"
    screen.dilution.setValue(0)
    screen._apply_spot()
    assert {sp.name: sp for sp in screen.editor.layout.spots()}[name].dilution_exp == 0
    screen.save_template("my grid")
    screen.save_for_experiment()
    saved = GridLayout.from_dict(store.layout_definition(exp) or {})
    moved = {s.name: s for s in saved.spots()}[name]
    assert moved.diameter_mm == 9.0
    assert "my grid" in LayoutLibrary(store.root).names()


def test_validation_screen(qtbot: QtBot, ctx: AppContext) -> None:
    """Build plan 9.2: import manual counts, see the agreement, export for R."""
    import numpy as np

    from colcount.data.plate_table import PlateRow, number_rows
    from colcount.data.store import CaptureInfo, ExperimentMeta
    from colcount.ui.validation import ValidationScreen

    store = ctx.store
    exp = store.create_experiment(
        ExperimentMeta("P", "VAL", "Ana"),
        number_rows([PlateRow("COL", float(i), 0.0, 3) for i in range(2)]),
    )
    for spec, n in zip(store.plate_specs(exp), (100, 50), strict=True):
        ids = store.save_capture(
            spec.id, {"BL": np.zeros((40, 50), np.uint16)}, CaptureInfo(5000, 0)
        )
        store.record_count(ids[0], n, [], "classical-1.0", "h")
    sheet = store.root / "manual.csv"
    sheet.write_text(
        "seq,counter_1_name,count_1,counter_2_name,count_2\n1,Ana,98,Bram,102\n2,Ana,49,Bram,51\n",
        encoding="utf-8",
    )

    w = window(qtbot, ctx)
    screen = w.show_screen("validation", experiment_db_id=exp)
    assert isinstance(screen, ValidationScreen)
    screen.import_sheet(sheet)
    assert screen.table.rowCount() == 4
    assert "2 plates, 4 manual counts" in screen.summary.text()
    assert "within 5 %" in screen.summary.text()
    out = screen.export()
    assert out is not None and out.exists()
    assert "manual_count" in out.read_text("utf-8")


def test_spiral_layout_offered_in_setup(qtbot: QtBot, ctx: AppContext) -> None:
    from colcount.analysis.spiral import SpiralLayout
    from colcount.ui.setup import SetupScreen

    w = window(qtbot, ctx)
    setup = w.show_screen("setup")
    assert isinstance(setup, SetupScreen)
    names = [setup.layout_box.itemText(i) for i in range(setup.layout_box.count())]
    assert "spread" in names and "spiral, 4 rings x 4 sectors" in names
    setup.layout_box.setCurrentText("spiral, 4 rings x 4 sectors")
    assert isinstance(setup.model.layout, SpiralLayout)
    setup.meta_edits["project_id"].setText("CH01")
    setup.drugs.setPlainText("COL: 0")
    setup.times.setText("0")
    setup.dilutions.setText("3")
    setup._build()
    exp = setup.create_experiment()
    assert exp is not None
    stored = ctx.store.layout_definition(exp)
    assert stored is not None and stored["kind"] == "spiral"
    w.current.leave()  # stop the run the setup screen started

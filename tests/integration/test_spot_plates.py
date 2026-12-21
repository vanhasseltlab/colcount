"""Build plan 8.2, 8.4, 8.5 (Sim): spot detection, per-spot counts and export, PFU."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from colcount.acquisition.profile import DEFAULT_PROFILES
from colcount.analysis.layouts import GridLayout, count_regions
from colcount.analysis.pipeline import analyze, fit_layout
from colcount.app.run_session import RunSession
from colcount.data.plate_table import PlateRow, number_rows
from colcount.data.store import DataStore, ExperimentMeta
from colcount.devices import synth
from colcount.devices.manager import Devices
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController

GRID = GridLayout("4 x 6", 4, 6, spot_diameter_mm=8.0, column_dilutions=(1, 2, 3, 4, 5, 6),
                  row_samples=("wt", "wt", "mut", "mut"))  # fmt: skip
COUNTS = [20, 9, 4, 1, 0, 0]  # per column


def spot_plate(shift: tuple[float, float] = (0.0, 0.0), seed: int = 3) -> synth.PlateSpec:
    spots = tuple(
        (s.x_mm + shift[0], s.y_mm + shift[1], 8.0, COUNTS[int(s.name[1:]) - 1])
        for s in GRID.spots()
    )
    return synth.PlateSpec(spots_mm=spots, colony_diameter_mm=0.8, min_gap_mm=0.15, seed=seed)


def expected() -> dict[str, int]:
    return {s.name: COUNTS[int(s.name[1:]) - 1] for s in GRID.spots()}


# Larger shifts push the outer spots into the rim band the analysis excludes.
@pytest.mark.parametrize("shift", [(0.0, 0.0), (1.8, -2.3), (-2.0, 1.5)])
def test_detect_grid_finds_the_spots(shift: tuple[float, float]) -> None:
    img = synth.generate(spot_plate(shift)).image
    fitted, center, um = fit_layout(img, GRID)
    assert fitted.offset_mm[0] == pytest.approx(shift[0], abs=0.6)
    assert fitted.offset_mm[1] == pytest.approx(shift[1], abs=0.6)
    r = analyze(img, "BL", layout=fitted, detect_layout=False)
    assert {x["name"]: x["count"] for x in r.regions} == expected()
    assert r.count == sum(expected().values())
    assert center and um


def test_analyze_detects_layout_itself_and_keeps_colonies() -> None:
    img = synth.generate(spot_plate((1.0, 1.0), seed=5)).image
    r = analyze(img, "BL", layout=GRID)
    per_spot = {x["name"]: x["count"] for x in r.regions}
    assert per_spot == expected()
    a1 = next(x for x in r.regions if x["name"] == "A1")
    assert len(a1["colonies"]) == a1["count"] == 20
    assert all(len(c) == 3 for c in a1["colonies"])


def test_colony_counted_in_one_spot_only() -> None:
    from colcount.analysis.measure import Colony

    g = GridLayout("t", 1, 2, pitch_x_mm=5.0, spot_diameter_mm=10.0)  # overlapping spots
    c = Colony(1, 2012.0, 1518.0, 10.0, 4.0, 0.13, 1.0, 1.0)
    counts = count_regions([c], g, (2012.0, 1518.0), 33.0)
    assert [x.count for x in counts] == [1, 0]


def test_spot_run_exports_one_row_per_spot(tmp_data_root: Path) -> None:
    ctrl = SimController(flip_time_scale=0.0)
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False,
                    plate=spot_plate((1.5, -1.0)))  # fmt: skip
    ctrl.open()
    cam.open()
    devices = Devices(cam, ctrl, True, True)
    store = DataStore(tmp_data_root)
    try:
        rows = number_rows([PlateRow("phage", 0.0, 0.0, 0, volume_ul=10.0)])
        exp = store.create_experiment(
            ExperimentMeta("P", "SPOT", "Ana", layout="grid"), rows,
            DEFAULT_PROFILES["clear agar"].to_dict(), layout=GRID.to_dict(),
        )  # fmt: skip
        assert store.layout_definition(exp) == GRID.to_dict()
        s = RunSession(store, devices, exp, DEFAULT_PROFILES["clear agar"], "Ana",
                       settle_s=0.01, led_settle_s=0.0)  # fmt: skip
        s.start()
        try:
            s.capture_now()
            assert s.wait_idle(120, until=lambda: s.rc.state.value == "DONE")
        finally:
            s.stop()
        export = store.export_rows(exp)
        by_region = {r.region: r for r in export}
        assert set(by_region) == set(expected())
        assert {k: v.auto_count for k, v in by_region.items()} == expected()
        # Per-spot dilution and sample reach the export, and the titre uses them.
        a1, a4 = by_region["A1"], by_region["A4"]
        assert (a1.dilution_exp, a1.sample) == (1, "wt")
        assert (a4.dilution_exp, by_region["C1"].sample) == (4, "mut")
        text = store.export_csv(exp).read_text("utf-8")
        assert "region,sample,region_volume_ul" in text
        assert f"A1,wt,,imaged,,20,,20,,{20 * 10**1 * 1000 / 10:.0f}" in text.replace(" ", "")
        # The layout survives a reindex.
        store.close()
        again = DataStore.reindex(tmp_data_root)
        try:
            assert again.layout_definition(exp) == GRID.to_dict()
            assert {r.region: r.auto_count for r in again.export_rows(exp)} == expected()
        finally:
            again.close()
    finally:
        devices.close()


def test_region_editor_layout_used_for_the_next_plate(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        rows = number_rows([PlateRow("phage", 0.0, 0.0, 0)])
        exp = store.create_experiment(ExperimentMeta("P", "E", "Ana"), rows, layout=GRID.to_dict())
        edited = GRID.shifted(1.0, 0.0)
        store.set_layout(exp, edited.to_dict(), "Ana")
        assert store.layout_definition(exp) == edited.to_dict()
        ev = store.events("layout_change")
        assert len(ev) == 1 and ev[0].details["name"] == "4 x 6"
    finally:
        store.close()


# ----------------------------------------------------------------- 8.5 PFU
def pfu_plate(n: int, **kw: object) -> synth.PlateSpec:
    """Clear plaques in a turbid lawn, backlight."""
    from colcount.devices.synth import MODE_LEVELS

    lawn = replace(MODE_LEVELS["BL"], agar=0.35, colony_contrast=0.8, colonies_bright=True)
    return synth.PlateSpec(n_colonies=n, levels=lawn, **kw)  # type: ignore[arg-type]


def test_pfu_counts_and_lawn_flags() -> None:
    s = synth.generate(pfu_plate(40, seed=6))
    r = analyze(s.image, "BL", count_type="PFU")
    assert r.count == 40 and not r.flags
    assert r.flags_extra["no_lawn"] is False and r.flags_extra["lawn_ratio"] < 0.85

    no_lawn = synth.generate(synth.PlateSpec(n_colonies=0, seed=7))  # clear agar, no lawn
    r2 = analyze(no_lawn.image, "BL", count_type="PFU")
    assert "no_lawn" in r2.flags and r2.unusable is False
    assert analyze(no_lawn.image, "BL", count_type="CFU").flags == []  # CFU plates unaffected


def test_pfu_confluent_lysis() -> None:
    """Plaques over more than half the plate: the titre cannot be read off."""
    from colcount.analysis.params import AnalysisParams
    from colcount.analysis.qc import lawn_check

    s = synth.generate(pfu_plate(250, colony_diameter_mm=3.0, seed=8, touching_fraction=0.5))
    r = analyze(s.image, "BL", count_type="PFU")
    assert r.count > 200 and r.flags_extra["confluent_lysis"] is False  # a third covered
    # Same image, but counted with a lower "everything is lysed" threshold.
    params = AnalysisParams(tntc_coverage=0.2)
    r2 = analyze(s.image, "BL", count_type="PFU", params=params)
    assert "confluent_lysis" in r2.flags and "tntc" in r2.flags
    assert lawn_check(s.image, np.ones(s.image.shape, bool), (2012.0, 1518.0), 1300.0, 33.0,
                      "BL", "PFU", coverage=0.9)["confluent_lysis"] is True  # fmt: skip


def test_pfu_spot_plate_counts() -> None:
    from colcount.devices.synth import MODE_LEVELS

    lawn = replace(MODE_LEVELS["BL"], agar=0.35, colony_contrast=0.8, colonies_bright=True)
    spec = replace(spot_plate((0.5, 0.5), seed=9), levels=lawn)
    r = analyze(synth.generate(spec).image, "BL", count_type="PFU", layout=GRID)
    assert {x["name"]: x["count"] for x in r.regions} == expected()

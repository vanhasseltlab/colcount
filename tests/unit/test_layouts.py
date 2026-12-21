"""Build plan 8.1, 8.3: grid layout templates and the region editor model."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from colcount.analysis.layouts import (
    GRID_TEMPLATES,
    GridLayout,
    Spot,
    detect_grid,
    layout_from_dict,
)
from colcount.app.region_editor import SPIRAL_TEMPLATES, LayoutLibrary, RegionEditor

UM = 33.0
CENTER = (2012.0, 1518.0)


def test_grid_geometry_and_names() -> None:
    g = GridLayout("t", 2, 3, pitch_x_mm=10, pitch_y_mm=8, spot_diameter_mm=6)
    spots = g.spots()
    assert [s.name for s in spots] == ["A1", "A2", "A3", "B1", "B2", "B3"]
    assert [(s.x_mm, s.y_mm) for s in spots[:3]] == [(-10.0, -4.0), (0.0, -4.0), (10.0, -4.0)]
    assert spots[3].y_mm == 4.0
    x, y, r = spots[1].to_px(CENTER, UM)
    assert (x, y) == (CENTER[0], CENTER[1] - 4.0 * 1000 / UM)
    assert r == pytest.approx(3.0 * 1000 / UM)


def test_per_column_dilution_and_row_sample() -> None:
    g = GridLayout("t", 2, 3, column_dilutions=(1, 2, 3), row_samples=("wt", "mut"))
    spots = {s.name: s for s in g.spots()}
    assert (spots["A1"].dilution_exp, spots["A1"].sample) == (1, "wt")
    assert (spots["B3"].dilution_exp, spots["B3"].sample) == (3, "mut")
    with pytest.raises(ValueError, match="dilution per column"):
        GridLayout("t", 2, 3, column_dilutions=(1, 2))
    with pytest.raises(ValueError, match="sample per row"):
        GridLayout("t", 2, 3, row_samples=("a",))
    with pytest.raises(ValueError, match="rows"):
        GridLayout("t", 0, 3)
    with pytest.raises(ValueError, match="positive"):
        GridLayout("t", 2, 3, spot_diameter_mm=0)


def test_overrides_shift_and_round_trip() -> None:
    g = GRID_TEMPLATES["6 x 6 spots (12 mm)"]
    moved = g.with_spot(Spot("B2", 1.0, 2.0, 9.0, 4, "wt"))
    spots = {s.name: s for s in moved.spots()}
    assert (spots["B2"].x_mm, spots["B2"].diameter_mm, spots["B2"].sample) == (1.0, 9.0, "wt")
    assert spots["A1"] == {s.name: s for s in g.spots()}["A1"]
    shifted = moved.shifted(2.0, -1.0)
    sp = {s.name: s for s in shifted.spots()}
    assert sp["B2"].x_mm == 3.0 and sp["A1"].x_mm == {s.name: s for s in g.spots()}["A1"].x_mm + 2
    again = GridLayout.from_dict(shifted.to_dict())
    assert again == shifted and again.spots() == shifted.spots()
    assert layout_from_dict(None) is None
    assert layout_from_dict({"kind": "something else"}) is None
    spiral = SPIRAL_TEMPLATES["spiral, 4 rings x 4 sectors"]
    assert layout_from_dict(spiral.to_dict()) == spiral
    with pytest.raises(ValueError, match="no spot"):
        g.with_spot(Spot("Z9", 0, 0, 5))


def test_region_editor(tmp_path: Path) -> None:
    g = GridLayout("t", 2, 2, spot_diameter_mm=10)
    ed = RegionEditor(g, CENTER, UM)
    assert ed.select_at(*ed.circles_px()[0][1:3]) == "A1"
    assert ed.select_at(CENTER[0], CENTER[1]) is None  # between the spots
    ed.select_at(*ed.circles_px()[3][1:3])
    assert ed.selected == "B2"
    ed.move(1.0, 0.0)
    ed.resize(2.0)
    ed.set_spot(dilution_exp=4, sample="wt")
    s = {x.name: x for x in ed.layout.spots()}["B2"]
    assert (s.x_mm, s.diameter_mm, s.dilution_exp, s.sample) == (7.0, 12.0, 4, "wt")
    ed.place(CENTER[0], CENTER[1])
    assert {x.name: x for x in ed.layout.spots()}["B2"].x_mm == pytest.approx(0.0)
    while ed.undo():
        pass
    assert ed.layout == g
    ed.selected = None
    ed.move(3.0, 0.0)  # whole grid
    assert ed.layout.offset_mm == (3.0, 0.0)
    with pytest.raises(ValueError, match="no spot"):
        ed.resize(1.0)


def test_layout_library(tmp_path: Path) -> None:
    lib = LayoutLibrary(tmp_path)
    assert lib.names() == list(GRID_TEMPLATES) + list(SPIRAL_TEMPLATES)
    g = GridLayout("mine", 2, 2)
    lib.save(g)
    assert "mine" in lib.names() and LayoutLibrary(tmp_path).get("mine") == g
    with pytest.raises(ValueError, match="new name"):
        lib.save(GRID_TEMPLATES["3 x 3 spots (20 mm)"])


def test_detect_grid_leaves_a_blank_plate_where_it_is() -> None:
    """No signal means no evidence: the layout must not drift to a corner."""
    g = GRID_TEMPLATES["3 x 3 spots (20 mm)"]
    blank = np.zeros((600, 800), np.float32)
    fitted = detect_grid(blank, g, (400.0, 300.0), 50.0)
    assert fitted == g

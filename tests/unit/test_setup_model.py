"""Build plan 5.5: the experiment setup view-model."""

from __future__ import annotations

from pathlib import Path

import pytest

from colcount.app.setup_model import SetupModel, next_experiment_id, parse_list
from colcount.data.csv_import import template_text
from colcount.data.store import DataStore


def test_next_experiment_id_and_parse_list() -> None:
    assert next_experiment_id("EXP02") == "EXP03"
    assert next_experiment_id("EXP09") == "EXP10"
    assert next_experiment_id("run9") == "run10"
    assert next_experiment_id("pilot") == "pilot2"
    assert next_experiment_id("") == "EXP01"
    assert parse_list("0, 0.5 1;2") == [0.0, 0.5, 1.0, 2.0]
    assert parse_list("2 3", int) == [2, 3]
    with pytest.raises(ValueError, match="x"):
        parse_list("1 x")


def test_time_kill_setup_scenario(tmp_data_root: Path) -> None:
    """A time-kill experiment set up the way the screen does it."""
    store = DataStore(tmp_data_root)
    try:
        m = SetupModel.from_last(store, "Ana")
        assert m.meta["experiment_id"] == "EXP01" and m.meta["project_id"] == ""
        assert m.errors() == ["project id is required", "the plate table is empty"]
        m.meta.update(project_id="CH01", species="E. coli", medium="MH agar")
        m.build({"control": "0", "COL": "0.5 1 2"}, "0 2 4", "2 3 4", replicates=2)
        assert len(m.rows) == 3 * (1 + 3) * 2 * 3
        assert [r.seq for r in m.rows] == list(range(1, len(m.rows) + 1))
        m.review_mode = "every_plate"
        exp = m.create(store)
        # Carry-forward for the next experiment of the same operator.
        n = SetupModel.from_last(store, "Ana")
        assert n.meta["project_id"] == "CH01" and n.meta["experiment_id"] == "EXP02"
        assert (n.meta["species"], n.meta["medium"], n.review_mode) == (
            "E. coli", "MH agar", "every_plate",
        )  # fmt: skip
        assert SetupModel.from_last(store, "Bram").meta["project_id"] == ""
        assert exp > 0
    finally:
        store.close()


def test_table_edits() -> None:
    m = SetupModel()
    m.build({"COL": "1 2"}, "0", "3")
    assert [(r.drug, r.concentration) for r in m.rows] == [("COL", 1.0), ("COL", 2.0)]
    m.set_cell(1, "concentration", "4")
    assert m.rows[1].concentration == 4.0 and m.rows[1].concentration_code == 2
    m.insert_row(2)
    assert len(m.rows) == 3 and m.rows[2].concentration == 4.0 and m.rows[2].seq == 3
    m.set_cell(2, "comment", "extra")
    m.set_cell(0, "volume_ul", "50")
    m.fill_down("volume_ul", 0, 2)
    assert [r.volume_ul for r in m.rows] == [50.0] * 3
    m.delete_rows([0, 2])
    assert [(r.seq, r.concentration) for r in m.rows] == [(1, 4.0)]
    with pytest.raises(ValueError, match="not a number"):
        m.set_cell(0, "dilution_exp", "abc")
    with pytest.raises(ValueError, match="empty"):
        m.set_cell(0, "time_point_h", " ")
    with pytest.raises(ValueError, match="positive"):
        m.set_cell(0, "dilution_exp", "-2")
    m.insert_row(0)
    assert m.rows[0].drug == "control"
    m.set_cell(0, "drug", " ")
    assert "plate 1: drug is empty" in m.errors()


def test_import_csv(tmp_path: Path) -> None:
    path = tmp_path / "t.csv"
    path.write_text(template_text(), encoding="utf-8")
    m = SetupModel()
    m.import_csv(path)
    assert m.rows and [r.seq for r in m.rows] == list(range(1, len(m.rows) + 1))


def test_pfu_defaults_to_pfu_profile(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        m = SetupModel.from_last(store, "Ana")
        m.meta.update(project_id="P", count_type="PFU")
        m.build({"phage": "0"}, "0", "3")
        m.create(store)
        assert SetupModel.from_last(store, "Ana").profile.name == "PFU"
    finally:
        store.close()

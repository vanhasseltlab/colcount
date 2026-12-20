"""Build plan 2.5: plate table generation; 2.6: CSV import."""

from __future__ import annotations

from pathlib import Path

import pytest

from colcount.data.csv_import import (
    PlateTableImportError,
    format_plate_table,
    parse_plate_table,
    read_plate_table,
    template_text,
)
from colcount.data.plate_table import (
    ConditionSet,
    DrugSpec,
    PlateRow,
    build_plate_table,
    carry_forward,
)

TIME_KILL = ConditionSet(
    drugs=[DrugSpec("COL", [0, 1, 4]), DrugSpec("CIP", [0.5, 0, 2])],
    time_points_h=[0, 2, 6, 24],
    dilutions=[2, 3, 4],
    replicates=["1", "2"],
)


def test_time_kill_example_has_144_rows() -> None:
    rows = build_plate_table(TIME_KILL)
    assert len(rows) == 2 * 3 * 4 * 3 * 2 == 144
    assert [r.seq for r in rows] == list(range(1, 145))


def test_time_kill_order_and_codes() -> None:
    rows = build_plate_table(TIME_KILL)
    key = [
        (r.time_point_h, r.drug, r.concentration, r.replicate_id, r.dilution_exp) for r in rows[:8]
    ]
    assert key == [
        (0, "COL", 0, "1", 2), (0, "COL", 0, "1", 3), (0, "COL", 0, "1", 4),
        (0, "COL", 0, "2", 2), (0, "COL", 0, "2", 3), (0, "COL", 0, "2", 4),
        (0, "COL", 1, "1", 2), (0, "COL", 1, "1", 3),
    ]  # fmt: skip
    # Time point is the outer loop: the first 36 plates are t = 0.
    assert {r.time_point_h for r in rows[:36]} == {0}
    assert rows[36].time_point_h == 2
    # Drugs in the order entered, concentrations ascending.
    assert [r.drug for r in rows[:36:6]] == ["COL"] * 3 + ["CIP"] * 3
    codes = {(r.drug, r.concentration): r.concentration_code for r in rows}
    assert codes == {("COL", 0): 0, ("COL", 1): 1, ("COL", 4): 2,
                     ("CIP", 0): 0, ("CIP", 0.5): 1, ("CIP", 2): 2}  # fmt: skip
    assert all(r.volume_ul == 100 for r in rows)


def test_dilutions_by_time_point() -> None:
    cs = ConditionSet([DrugSpec("COL", [1])], [0, 24], [4, 5], dilutions_by_time={24: [1, 2, 3]})
    rows = build_plate_table(cs)
    assert [r.dilution_exp for r in rows] == [4, 5, 1, 2, 3]


@pytest.mark.parametrize(
    "cs",
    [
        ConditionSet([], [0], [1]),
        ConditionSet([DrugSpec("A", [1])], [], [1]),
        ConditionSet([DrugSpec("A", [1])], [0], []),
        ConditionSet([DrugSpec("A", [1]), DrugSpec("A", [2])], [0], [1]),
    ],
)
def test_invalid_conditions(cs: ConditionSet) -> None:
    with pytest.raises(ValueError):
        build_plate_table(cs)


def test_carry_forward() -> None:
    rows = [
        {"drug": "COL", "concentration": "1", "comment": "x"},
        {"drug": "", "concentration": None, "comment": ""},
    ]
    out = carry_forward(rows, ["drug", "concentration"])
    assert out[1] == {"drug": "COL", "concentration": "1", "comment": ""}


# ------------------------------------------------------------------ 2.6 import
def test_template_loads_with_carry_forward() -> None:
    rows = parse_plate_table(template_text())
    assert len(rows) == 10
    assert rows[1] == PlateRow(
        "COL", 0.0, 0.0, 3, "1", 100.0, "", None, seq=2, concentration_code=0
    )
    assert rows[3].concentration == 0.5 and rows[3].concentration_code == 1
    assert rows[6].comment == "cells clumped"
    assert rows[7].comment == ""  # comments are not carried forward


def test_template_round_trip(tmp_path: Path) -> None:
    rows = parse_plate_table(template_text())
    path = tmp_path / "table.csv"
    path.write_text(format_plate_table(rows), encoding="utf-8")
    assert read_plate_table(path) == rows


def test_generated_table_round_trip() -> None:
    rows = build_plate_table(TIME_KILL)
    assert parse_plate_table(format_plate_table(rows)) == rows


def test_dutch_excel_semicolon_and_decimal_comma(tmp_path: Path) -> None:
    text = "\ufeffDrug;Concentration;Time_point_h;Dilution;Replicate\nCOL;0,5;1,5;3;A\n;;;4;\n"
    path = tmp_path / "nl.csv"
    path.write_text(text, encoding="utf-8")
    rows = read_plate_table(path)
    assert [(r.concentration, r.time_point_h, r.dilution_exp, r.replicate_id) for r in rows] == [
        (0.5, 1.5, 3, "A"),
        (0.5, 1.5, 4, "A"),
    ]


def test_bad_rows_reported_with_line_numbers() -> None:
    text = (
        "drug,concentration,time_point_h,dilution\n"
        ",1,0,2\n"  # line 2: no drug to copy
        "COL,abc,0,2\n"  # line 3
        "COL,1,0,2.5\n"  # line 4
        "COL,1,-1,2\n"  # line 5
        "\n"
        "COL,1,0,\n"  # line 7: dilution is not carried forward
        "COL,1,0,25\n"  # line 8
        "COL,1,0,3\n"  # fine
    )
    with pytest.raises(PlateTableImportError) as info:
        parse_plate_table(text)
    errs = info.value.errors
    assert any(e.startswith("line 2: 'drug'") for e in errs)
    assert any(e.startswith("line 3: 'concentration'") for e in errs)
    assert any(e.startswith("line 4: 'dilution'") and "whole number" in e for e in errs)
    assert any(e.startswith("line 5: 'time_point_h'") for e in errs)
    assert any(e.startswith("line 7: 'dilution'") for e in errs)
    assert any(e.startswith("line 8: 'dilution'") for e in errs)
    assert not any(e.startswith("line 9") for e in errs)


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("", "empty"),
        ("drug,concentration\n", "missing column(s) time_point_h, dilution"),
        (
            "drug,concentration,time_point_h,dilution,colour\nA,1,0,1,red\n",
            "unknown column(s) colour",
        ),
        ("drug,concentration,time_point_h,dilution\n", "no plate rows"),
    ],
)
def test_bad_files(text: str, fragment: str) -> None:
    with pytest.raises(
        PlateTableImportError, match=fragment.replace("(", r"\(").replace(")", r"\)")
    ):
        parse_plate_table(text)

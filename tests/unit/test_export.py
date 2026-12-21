"""Build plan 2.7: CSV export."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from colcount.data.export import ExportHeader, ExportRow, format_export, titre_per_ml

GOLDEN = Path(__file__).resolve().parent.parent / "data" / "golden" / "export_v1.csv"


def test_cfu_per_ml_example() -> None:
    assert titre_per_ml(57, 4, 100) == pytest.approx(5.7e6)
    assert titre_per_ml(None, 4, 100) is None
    assert titre_per_ml(10, 0, 10) == pytest.approx(1000)
    with pytest.raises(ValueError):
        titre_per_ml(1, 1, 0)


def example() -> tuple[ExportHeader, list[ExportRow]]:
    header = ExportHeader(
        experiment={
            "project_id": "CH01", "experiment_id": "EXP02", "operator": "Ana",
            "species": "E. coli", "strain": "ATCC 25922", "count_type": "CFU",
            "medium": "MH agar", "concentration_unit": "mg/L", "notes": "first\nrun",
        },
        software_version="0.1.0",
        exported_at=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
        profile={"name": "clear agar", "modes": ["BL"]},
    )  # fmt: skip
    base = dict(drug="COL", concentration=2.0, concentration_code=1, time_point_h=10.0,
                volume_ul=100.0, replicate_id="1", region="plate")  # fmt: skip
    rows = [
        ExportRow(seq=1, dilution_exp=4, status="imaged", auto_count=57, image_file="a.tiff", **base),
        ExportRow(seq=2, dilution_exp=5, status="imaged", auto_count=7, corrected_count=9,
                  flags=("merged", "focus"), image_file="b.tiff", reviewed_by="Bram", **base),
        ExportRow(seq=3, dilution_exp=6, status="skipped", skip_reason="plate cracked", **base),
        ExportRow(seq=4, dilution_exp=2, status="imaged", auto_count=1200, flags=("tntc",),
                  image_file="d.tiff", comment='said "hi", twice', **base),
    ]  # fmt: skip
    return header, rows


def test_golden_file() -> None:
    text = format_export(*example())
    # To change the format on purpose: write the new text to GOLDEN, review the diff, commit.
    assert text == GOLDEN.read_text(encoding="utf-8")


def test_final_count_prefers_correction() -> None:
    _, rows = example()
    assert rows[0].final_count == 57
    assert rows[1].final_count == 9
    assert rows[2].final_count is None


def test_pfu_column_name() -> None:
    header, rows = example()
    header = ExportHeader({**header.experiment, "count_type": "PFU"}, "0.1.0", header.exported_at)
    text = format_export(header, rows)
    assert ",pfu_per_ml," in text
    body = text.split("# titre_formula_spiral:")[1].split("\n", 1)[1]
    assert "cfu_per_ml" not in body


def test_readable_with_comment_skipping() -> None:
    import csv
    import io

    text = format_export(*example())
    body = [line for line in text.splitlines(keepends=True) if not line.startswith("#")]
    records = list(csv.DictReader(io.StringIO("".join(body))))
    assert len(records) == 4
    assert float(records[0]["cfu_per_ml"]) == pytest.approx(5.7e6)
    assert records[1]["final_count"] == "9"
    assert records[2]["cfu_per_ml"] == ""
    assert records[3]["comment"] == 'said "hi", twice'


def test_spiral_titre_uses_the_plate_dilution() -> None:
    """A spiral sector's titre is per ml of the original sample, dilution included."""
    header, rows = example()
    sector = ExportRow(
        seq=5, dilution_exp=3, status="imaged", auto_count=40, image_file="e.tiff",
        drug="COL", concentration=2.0, concentration_code=1, time_point_h=10.0,
        volume_ul=100.0, replicate_id="1", region="R1S1", volume_ul_region=20.0,
    )  # fmt: skip
    text = format_export(header, [*rows, sector])
    assert "final_count * 10^dilution_exp * 1000 / region_volume_ul" in text
    expected = titre_per_ml(40, 3, 20.0)
    assert expected is not None
    line = next(ln for ln in text.splitlines() if ln.startswith("CH01,") and ",R1S1," in ln)
    assert float(line.split(",")[-4]) == pytest.approx(expected)

"""Build plan 9.1: spiral layout, deposition table and per-sector counting."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from colcount.analysis.measure import Colony
from colcount.analysis.spiral import (
    SpiralError,
    SpiralLayout,
    count_spiral,
    countable,
    read_deposition_table,
    titre_per_ml,
)

UM = 33.0
CENTER = (2012.0, 1518.0)


def colony_at(label: int, r_mm: float, angle_deg: float) -> Colony:
    k = 1000.0 / UM
    a = math.radians(angle_deg)
    return Colony(label, CENTER[0] + r_mm * k * math.cos(a), CENTER[1] + r_mm * k * math.sin(a),
                  10.0, 4.0, 0.13, 1.0, 1.0)  # fmt: skip


def test_regions_and_volumes() -> None:
    lay = SpiralLayout(ring_edges_mm=(8.0, 16.0, 24.0), sectors=4)
    assert lay.region_names() == [f"R{i}S{s}" for i in (1, 2) for s in (1, 2, 3, 4)]
    assert lay.region("R2S3") == (16.0, 24.0, 180.0, 270.0)
    whole = SpiralLayout(ring_edges_mm=(8.0, 16.0), sectors=1)
    assert whole.region_names() == ["R1"]
    # A sector gets its share of the volume between the two radii.
    full = whole.volume_ul(8.0, 16.0)
    assert lay.volume_ul(8.0, 16.0) == pytest.approx(full / 4)
    assert full == pytest.approx(38.5 - 25.0)  # from the example table


def test_layout_validation_and_round_trip() -> None:
    with pytest.raises(SpiralError, match="two ring edges"):
        SpiralLayout(ring_edges_mm=(8.0,))
    with pytest.raises(SpiralError, match="increase"):
        SpiralLayout(ring_edges_mm=(16.0, 8.0))
    with pytest.raises(SpiralError, match="outside the dish"):
        SpiralLayout(ring_edges_mm=(8.0, 60.0))
    with pytest.raises(SpiralError, match="sector"):
        SpiralLayout(sectors=0)
    lay = SpiralLayout(sectors=3)
    assert SpiralLayout.from_dict(lay.to_dict()) == lay
    with pytest.raises(SpiralError, match="no region"):
        lay.region("R9S9")
    with pytest.raises(SpiralError, match="no volume"):
        lay.volume_ul(36.0, 36.0)


def test_deposition_table_file(tmp_path: Path) -> None:
    p = tmp_path / "table.csv"
    p.write_text("radius_mm,volume_ul\n16,38.5\n8,25\n", encoding="utf-8")
    assert read_deposition_table(p) == [(8.0, 25.0), (16.0, 38.5)]
    p.write_text("radius_mm,volume_ul\n8,25\n16,20\n", encoding="utf-8")
    with pytest.raises(SpiralError, match="not decrease"):
        read_deposition_table(p)
    p.write_text("radius,volume\n8,25\n", encoding="utf-8")
    with pytest.raises(SpiralError):
        read_deposition_table(p)


def test_counting_by_ring_and_sector() -> None:
    lay = SpiralLayout(ring_edges_mm=(8.0, 16.0, 24.0), sectors=4)
    colonies = [
        colony_at(1, 10.0, 10.0),  # R1S1
        colony_at(2, 10.0, 100.0),  # R1S2
        colony_at(3, 20.0, 10.0),  # R2S1
        colony_at(4, 30.0, 10.0),  # outside the rings
        colony_at(5, 4.0, 10.0),  # inside the inner edge
    ]
    counts = {c.name: c.count for c in count_spiral(colonies, lay, CENTER, UM)}
    assert counts["R1S1"] == 1 and counts["R1S2"] == 1 and counts["R2S1"] == 1
    assert sum(counts.values()) == 3
    # A rotated plate: the 0° mark angle shifts every sector with it.
    rotated = [
        colony_at(i + 1, r, a + 45.0) for i, (r, a) in enumerate([(10.0, 10.0), (10.0, 100.0)])
    ]
    turned = {c.name: c.count for c in count_spiral(rotated, lay, CENTER, UM, zero_angle_deg=45.0)}
    assert turned["R1S1"] == 1 and turned["R1S2"] == 1


def test_titre_uses_countable_segments() -> None:
    lay = SpiralLayout(ring_edges_mm=(8.0, 16.0, 24.0), sectors=1)
    colonies = [colony_at(i + 1, 10.0, i * 7.0) for i in range(50)]
    colonies += [colony_at(100 + i, 20.0, i * 11.0) for i in range(5)]
    counts = count_spiral(colonies, lay, CENTER, UM)
    assert [c.count for c in counts] == [50, 5]
    good = countable(counts)
    assert [c.name for c in good] == ["R1"]
    expected = 50 * 1000.0 / lay.volume_ul(8.0, 16.0)
    assert titre_per_ml(counts) == pytest.approx(expected)
    assert good[0].per_ml == pytest.approx(expected)
    assert titre_per_ml(counts, min_count=1000) is None  # nothing countable

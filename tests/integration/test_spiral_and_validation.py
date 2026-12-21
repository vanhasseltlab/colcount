"""Build plan 9.1-9.4 (Sim): spiral plates end to end, validation mode, ML slot."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from colcount.analysis.pipeline import analyze
from colcount.analysis.segmenter import ClassicalSegmenter, MLSegmenter, get_segmenter
from colcount.analysis.spiral import SpiralLayout, find_zero_angle
from colcount.app.edit_model import EditModel
from colcount.data.plate_table import PlateRow, number_rows
from colcount.data.review import review_items
from colcount.data.store import CaptureInfo, DataStore, ExperimentMeta
from colcount.data.validation import (
    TEMPLATE,
    ValidationError,
    agreement,
    export_validation,
    match,
    parse_manual_counts,
)
from colcount.devices import synth

UM = 33.0
LAYOUT = SpiralLayout(ring_edges_mm=(8.0, 16.0, 24.0), sectors=4)


def spiral_image(per_ring: tuple[int, int] = (40, 12), seed: int = 2) -> np.ndarray:
    """Colonies spread evenly over two rings, like a spiral deposit."""
    rng = np.random.default_rng(seed)
    points: list[tuple[float, float]] = []
    for ring, n in zip(((8.0, 16.0), (16.0, 24.0)), per_ring, strict=True):
        placed = 0
        while placed < n:
            r = math.sqrt(rng.uniform(ring[0] ** 2 + 4, ring[1] ** 2 - 4))
            a = rng.uniform(0, 2 * math.pi)
            p = (r * math.cos(a), r * math.sin(a))
            if all(math.hypot(p[0] - q[0], p[1] - q[1]) > 2.0 for q in points):
                points.append(p)
                placed += 1
    spots = [(x, y, 0.4, 1) for x, y in points]  # one colony per tiny spot
    spec = synth.PlateSpec(
        spots_mm=tuple(spots), colony_diameter_mm=0.7, min_gap_mm=0.15, seed=seed
    )
    return synth.generate(spec).image


# ------------------------------------------------------------------- 9.1
def test_zero_mark_angle_found() -> None:
    img = synth.generate(synth.PlateSpec(n_colonies=60, seed=2)).image
    r = analyze(img, "BL")
    assert r.plate_center is not None
    angle = find_zero_angle(img, r.plate_center, UM)
    assert angle == pytest.approx(0.0, abs=1.5) or angle == pytest.approx(360.0, abs=1.5)


def test_spiral_analysis_counts_per_sector() -> None:
    img = spiral_image()
    r = analyze(img, "BL", layout=LAYOUT)
    assert len(r.regions) == 8
    by_ring = {1: 0, 2: 0}
    for reg in r.regions:
        by_ring[int(reg["name"][1])] += reg["count"]
        assert reg["volume_ul"] > 0
        assert reg["r_outer_mm"] > reg["r_inner_mm"]
    assert by_ring[1] == 40 and by_ring[2] == 12
    assert sum(by_ring.values()) == r.count


def test_spiral_run_export_has_sector_volumes(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        rows = number_rows([PlateRow("strain A", 0.0, 0.0, 0, volume_ul=50.0)])
        exp = store.create_experiment(
            ExperimentMeta("P", "SPIR", "Ana", layout="spiral"), rows, layout=LAYOUT.to_dict()
        )
        spec = store.plate_specs(exp)[0]
        img = spiral_image()
        ids = store.save_capture(spec.id, {"BL": np.asarray(img)}, CaptureInfo(5000, 0))
        result = analyze(img, "BL", layout=LAYOUT)
        for reg in result.regions:
            store.record_count(ids[0], reg["count"], result.flags, "classical-1.0", "h",
                               region=reg["name"], colonies=reg["colonies"])  # fmt: skip
        export = {r.region: r for r in store.export_rows(exp)}
        assert len(export) == 8
        r1s1 = export["R1S1"]
        assert r1s1.volume_ul_region == pytest.approx(LAYOUT.volume_ul(8.0, 16.0))
        text = store.export_csv(exp).read_text("utf-8")
        assert "region_volume_ul" in text and "titre_formula_spiral" in text
        # The titre of a sector uses its own volume, not the plating volume.
        expected = r1s1.auto_count * 1000.0 / r1s1.volume_ul_region
        assert f",{expected:.6g}," in text.replace(" ", "") or f",{expected:.0f}," in text
    finally:
        store.close()


# ------------------------------------------------------------------- 9.2
def small_experiment(store: DataStore, counts: list[int]) -> int:
    rows = number_rows([PlateRow("COL", float(i), 0.0, 3) for i in range(len(counts))])
    exp = store.create_experiment(ExperimentMeta("P", "VAL", "Ana"), rows)
    for spec, n in zip(store.plate_specs(exp), counts, strict=True):
        ids = store.save_capture(
            spec.id, {"BL": np.zeros((40, 50), np.uint16)}, CaptureInfo(5000, 0)
        )
        store.record_count(ids[0], n, [], "classical-1.0", "h")
    return exp


def test_parse_manual_sheet() -> None:
    rows = parse_manual_counts(
        "image_file,seq,counter_1_name,count_1,counter_2_name,count_2\n"
        "a.tiff,1,Ana,100,Bram,104\n"
        ",2,Ana,52,Bram,50\n"
    )
    assert [r.seq for r in rows] == [1, 2]
    assert rows[0].count_1 == 100 and rows[0].count_2 == 104 and rows[0].counter_2 == "Bram"
    assert parse_manual_counts("plate,count1\n1,10\n")[0].count_1 == 10
    with pytest.raises(ValidationError, match="no manual count"):
        parse_manual_counts("seq,notes\n1,x\n")
    with pytest.raises(ValidationError, match="whole numbers"):
        parse_manual_counts("seq,count_1\n1,many\n")
    with pytest.raises(ValidationError, match="negative"):
        parse_manual_counts("seq,count_1\n1,-5\n")
    with pytest.raises(ValidationError, match="no rows"):
        parse_manual_counts(TEMPLATE.split("\n")[0] + "\n")


def test_match_and_agreement(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        exp = small_experiment(store, [100, 50, 10])
        manual = parse_manual_counts(
            "seq,counter_1_name,count_1,counter_2_name,count_2\n"
            "1,Ana,98,Bram,102\n2,Ana,52,Bram,48\n3,Ana,10,Bram,10\n"
        )
        rows = match(store, exp, manual)
        assert len(rows) == 6
        a = agreement(rows)
        assert a.n_plates == 3 and a.n_counts == 6
        assert a.max_relative_difference == pytest.approx(abs(50 - 48) / 48, rel=1e-3)
        assert a.within_5_percent == 1.0
        assert a.between_counters is not None and a.between_counters > 0
        with pytest.raises(ValidationError, match="no plate"):
            match(store, exp, parse_manual_counts("seq,count_1\n9,5\n"))
    finally:
        store.close()


def test_validation_export_counts_corrections(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        exp = small_experiment(store, [100, 50])
        item = review_items(store, exp)[0]
        m = EditModel.from_colonies([])
        m.set_override(96)
        store.add_correction(item.count_id, "Bram", **m.correction())
        sheet = store.root / "manual.csv"
        sheet.write_text("seq,count_1\n1,95\n2,52\n", encoding="utf-8")
        out, stats = export_validation(store, exp, sheet)
        assert out.name == "manual_validation.csv"
        text = out.read_text("utf-8")
        assert "# format: colcount validation v1" in text
        assert "# project_id: P" in text and "# n_plates: 2" in text
        lines = [ln for ln in text.splitlines() if not ln.startswith("#")]
        assert lines[0].startswith("seq,image_file,region,counter,manual_count,auto_count")
        # The corrected count wins over the automatic one in final_count.
        assert ",100,96,96,1," in lines[1]
        assert stats.n_counts == 2 and stats.between_counters is None
        assert store.events("export_validation")
    finally:
        store.close()


# ------------------------------------------------------------- 9.3 / 9.4
def test_segmenter_falls_back_without_model_or_gpu(tmp_path: Path) -> None:
    seg, why = get_segmenter()
    assert isinstance(seg, ClassicalSegmenter) and "no model configured" in why
    missing = tmp_path / "model.pt"
    seg, why = get_segmenter(missing)
    assert isinstance(seg, ClassicalSegmenter) and "no model" in why
    missing.write_bytes(b"not a model")
    seg, why = get_segmenter(missing, allow_cpu=True)
    assert isinstance(seg, ClassicalSegmenter) and "shipped" in why
    with pytest.raises(NotImplementedError):
        MLSegmenter(missing, allow_cpu=True).load()
    r = analyze(synth.generate(synth.PlateSpec(n_colonies=20, seed=3)).image, "BL")
    assert r.count == 20 and r.segmenter.startswith("classical")


def test_training_set_export(tmp_data_root: Path, tmp_path: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        rows = number_rows([PlateRow("COL", float(i), 0.0, 3) for i in range(6)])
        exp = store.create_experiment(ExperimentMeta("P", "ML", "Ana"), rows)
        for spec in store.plate_specs(exp):
            ids = store.save_capture(
                spec.id, {"BL": np.zeros((60, 80), np.uint16)}, CaptureInfo(5000, 0)
            )
            cid = store.record_count(ids[0], 2, [], "classical-1.0", "h",
                                     colonies=[(10, 10, 4), (20, 20, 4)])  # fmt: skip
            m = EditModel.from_colonies(store.colony_points(cid))
            m.add(30.0, 30.0)
            store.add_correction(cid, "Bram", **m.correction())
    finally:
        store.close()
    out = tmp_path / "train"
    r = subprocess.run(
        [sys.executable, "scripts/export_training_set.py", "--data-root", str(tmp_data_root),
         "--out", str(out)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert "train:" in r.stdout
    total = 0
    for name in ("train", "val", "test"):
        data = json.loads((out / f"{name}.json").read_text("utf-8"))
        total += len(data["images"])
        assert all(len(data["annotations"]) == 3 * len(data["images"]) for _ in [0])
    assert total == 6
    assert len((out / "images.txt").read_text("utf-8").strip().splitlines()) == 6


# ------------------------------------------- review of the step 6-9 stack
def test_missing_zero_mark_flags_drift() -> None:
    """Without the 0° mark every sector is rotated: the plate must be flagged."""
    plain = synth.generate(spec=synth.PlateSpec(n_colonies=60, draw_marks=False, seed=5)).image
    result = analyze(plain, "BL", layout=LAYOUT)
    assert "drift" in result.flags
    assert any("zero_mark_missing" in w for w in result.drift_warnings)


def test_spiral_layout_from_partial_dict() -> None:
    """A layouts.json written by hand, without the ring table, still loads."""
    layout = SpiralLayout.from_dict({"name": "hand written", "kind": "spiral"})
    assert layout.name == "hand written"
    assert len(layout.ring_edges_mm) >= 2 and layout.table_ul


def test_manual_count_matches_the_whole_spot_plate(tmp_data_root: Path) -> None:
    """A spot plate exports one row per spot; the manual sheet holds one number."""
    store = DataStore(tmp_data_root)
    try:
        rows = number_rows([PlateRow("strain A", 0.0, 0.0, 0, volume_ul=50.0)])
        exp = store.create_experiment(
            ExperimentMeta("P", "SPIR2", "Ana", layout="spiral"), rows, layout=LAYOUT.to_dict()
        )
        spec = store.plate_specs(exp)[0]
        img = spiral_image()
        ids = store.save_capture(spec.id, {"BL": np.asarray(img)}, CaptureInfo(5000, 0))
        result = analyze(img, "BL", layout=LAYOUT)
        total = 0
        for reg in result.regions:
            total += reg["count"]
            store.record_count(ids[0], reg["count"], [], "classical-1.0", "h",
                               region=reg["name"], colonies=reg["colonies"])  # fmt: skip
        matched = match(store, exp, parse_manual_counts(f"seq,count_1\n1,{total}\n"))
        assert len(matched) == 1
        assert matched[0].auto_count == total and matched[0].final_count == total
        assert "regions" in matched[0].region
        assert agreement(matched).max_relative_difference == pytest.approx(0.0)
    finally:
        store.close()

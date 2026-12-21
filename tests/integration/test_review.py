"""Build plan 6.2, 6.3, 6.5: review queue, correction storage, COCO export."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from colcount.app.edit_model import EditModel
from colcount.data.coco import coco_dataset, export_coco, final_points
from colcount.data.plate_table import ConditionSet, DrugSpec, build_plate_table
from colcount.data.review import (
    ReviewFilter,
    ReviewQueue,
    review_items,
    sample,
    sample_rank,
    select_items,
)
from colcount.data.store import CaptureInfo, DataStore, ExperimentMeta

T0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def colonies_for(seq: int) -> list[tuple[float, float, float]]:
    return [(20.0 + 15 * i, 30.0 + seq, 6.0 + i % 3) for i in range(5 + seq % 4)]


def build(store: DataStore, exp_name: str, n_conc: int = 5) -> int:
    rows = build_plate_table(ConditionSet([DrugSpec("COL", list(range(n_conc)))], [0], [3, 4]))
    exp = store.create_experiment(ExperimentMeta("CH01", exp_name, "Ana"), rows, created=T0)
    for spec in store.plate_specs(exp):
        t = T0 + timedelta(minutes=spec.seq)
        img = np.zeros((120, 200), np.uint16) + spec.seq
        ids = store.save_capture(spec.id, {"BL": img}, CaptureInfo(5000, 0, captured_at=t))
        cols = colonies_for(spec.seq)
        flags = ["merged"] if spec.seq % 3 == 0 else []
        store.record_count(ids[0], len(cols), flags, "classical-1.0", "h", created=t,
                           colonies=cols)  # fmt: skip
    return exp


@pytest.fixture
def store(tmp_data_root: Path) -> DataStore:
    s = DataStore(tmp_data_root)
    yield s  # type: ignore[misc]
    s.close()


def test_colony_points_round_trip(store: DataStore) -> None:
    exp = build(store, "E1", 2)
    items = review_items(store, exp)
    assert len(items) == 4
    for it in items:
        assert store.colony_points(it.count_id) == colonies_for(it.seq)


def test_filters_flagged_all_dates(store: DataStore) -> None:
    exp = build(store, "E1")
    items = review_items(store)
    assert [i.seq for i in items] == list(range(1, 11))
    flagged = select_items(items, ReviewFilter("flagged"))
    assert [i.seq for i in flagged] == [3, 6, 9]
    late = select_items(items, ReviewFilter("all", date_from=T0 + timedelta(minutes=8)))
    assert [i.seq for i in late] == [8, 9, 10]
    early = select_items(items, ReviewFilter("all", date_to=T0 + timedelta(minutes=3)))
    assert [i.seq for i in early] == [1, 2]
    assert select_items(items, ReviewFilter("all", experiment_db_id=exp + 1)) == []


def test_sampling_reproducible_per_experiment(store: DataStore) -> None:
    build(store, "E1")
    build(store, "E2", 10)
    items = review_items(store)
    s10 = sample(items, 0.1)
    assert len(s10) == 1 + 2  # ceil per experiment: 10 plates -> 1, 20 plates -> 2
    assert sample(list(reversed(items)), 0.1) == s10  # order does not matter
    s30 = sample(items, 0.3)
    assert {i.count_id for i in s10} <= {i.count_id for i in s30}
    assert sample(items, 0.0) == [] and len(sample(items, 1.0)) == len(items)
    assert sample_rank("CH01", "E1", 1) == sample_rank("CH01", "E1", 1)
    assert sample_rank("CH01", "E1", 1) != sample_rank("CH01", "E2", 1)


def test_queue_correct_and_export(store: DataStore) -> None:
    """6.3: export shows both counts and final_count prefers the corrected one."""
    exp = build(store, "E1")
    q = ReviewQueue(store, ReviewFilter("flagged", experiment_db_id=exp))
    assert len(q) == 3 and q.current is not None and q.current.seq == 3
    item = q.current
    model = EditModel.from_colonies(store.colony_points(item.count_id))
    model.click(20.0, 33.0)  # remove the first colony
    model.add(150.0, 90.0)
    model.add(160.0, 90.0)
    store.add_correction(item.count_id, "Bram", **model.correction())
    q.refresh()
    assert len(q) == 2 and q.current is not None and q.current.seq == 6
    assert q.next() is not None and q.next() is None and q.previous() is not None
    q.set_filter(ReviewFilter("flagged", experiment_db_id=exp, unreviewed_only=False))
    reviewed = [i for i in q.items if i.reviewed]
    assert [(i.seq, i.auto_count, i.corrected_count, i.reviewed_by) for i in reviewed] == [
        (3, 8, 9, "Bram")
    ]
    row = next(r for r in store.export_rows(exp) if r.seq == 3)
    assert (row.auto_count, row.corrected_count, row.final_count) == (8, 9, 9)
    # A later override by number wins.
    store.add_correction(item.count_id, "Bram", 9, override_count=12, comment="smear")
    row = next(r for r in store.export_rows(exp) if r.seq == 3)
    assert (row.corrected_count, row.final_count) == (12, 12)
    text = store.export_csv(exp).read_text("utf-8")
    assert "auto_count" in text and "corrected_count" in text and "final_count" in text


def correct_some(store: DataStore, exp: int) -> dict[int, int]:
    """Correct plates 1, 2 and 4 by clicking, plate 5 by overriding; returns seq -> count."""
    out = {}
    for it in review_items(store, exp):
        if it.seq not in (1, 2, 4, 5):
            continue
        m = EditModel.from_colonies(store.colony_points(it.count_id))
        if it.seq == 5:
            m.set_override(99)
        else:
            m.click(m.points[0].x, m.points[0].y)
            for k in range(it.seq):
                m.add(100.0 + 10 * k, 100.0)
            out[it.seq] = m.point_count
        store.add_correction(it.count_id, "Bram", **m.correction())
    return out


def test_coco_export_validates_and_counts_match(store: DataStore, tmp_path: Path) -> None:
    from pycocotools.coco import COCO

    exp = build(store, "E1")
    expected = correct_some(store, exp)
    path = tmp_path / "coco.json"
    data = export_coco(store, path, [exp])
    assert len(data["images"]) == 3
    assert data["info"]["skipped"] == ["CH01/E1 plate 5: count overridden by number"]
    coco = COCO(str(path))  # parses and indexes: the format is valid
    for img in coco.dataset["images"]:
        anns = coco.loadAnns(coco.getAnnIds(imgIds=[img["id"]]))
        assert len(anns) == img["count"] == expected[img["seq"]]
        assert (img["width"], img["height"]) == (200, 120)
        for a in anns:
            x, y, w, h = a["bbox"]
            assert w > 0 and h > 0 and x >= 0 and y >= 0 and x + w <= 200 and y + h <= 120
    assert store.events("export_coco")


def test_coco_skips_uncorrected_and_survives_reindex(store: DataStore, tmp_path: Path) -> None:
    exp = build(store, "E1")
    assert coco_dataset(store)["images"] == []
    correct_some(store, exp)
    before = coco_dataset(store, created=T0)
    root = store.root
    store.close()
    (root / "colcount.sqlite").unlink()
    re = DataStore.reindex(root)
    try:
        after = coco_dataset(re, created=T0)
        assert after == before
    finally:
        re.close()


def test_reassign_keeps_colonies(store: DataStore) -> None:
    rows = build_plate_table(ConditionSet([DrugSpec("COL", [0, 1])], [0], [3]))
    exp = store.create_experiment(ExperimentMeta("CH01", "E3", "Ana"), rows)
    a, b = store.plate_specs(exp)
    ids = store.save_capture(a.id, {"BL": np.zeros((50, 60), np.uint16)}, CaptureInfo(5000, 0))
    cid = store.record_count(ids[0], 2, [], "v", "h", colonies=[(1, 2, 3), (4, 5, 6)])
    store.reassign_images(a.id, b.id, "Ana")
    assert store.colony_points(cid) == [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)]


def test_final_points_matching() -> None:
    cols = [(10.0, 10.0, 5.0), (20.0, 10.0, 5.0)]
    assert final_points(cols, [[1.0, 1.0]], [[20.004, 9.996]]) == [
        (10.0, 10.0, 5.0),
        (1.0, 1.0, 0.0),
    ]
    assert final_points(cols, [], [[50.0, 50.0]]) == cols  # nothing near: nothing removed


def test_sidecar_holds_colonies(store: DataStore) -> None:
    build(store, "E1", 1)
    sc_path = next((store.root / "Ana" / "CH01" / "E1").glob("*_D3_R1.json"))
    sc = json.loads(sc_path.read_text("utf-8"))
    assert sc["analysis"][0]["colonies"][0] == [20.0, 31.0, 6.0]
    shutil.copy(sc_path, sc_path.with_suffix(".bak"))  # junk next to it is ignored by reindex

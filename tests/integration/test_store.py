"""Build plan 2.8 (Sim): store, events log and reindex give an identical export."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from colcount.data.imageio import read_sidecar, verify_image
from colcount.data.plate_table import ConditionSet, DrugSpec, build_plate_table
from colcount.data.store import CaptureInfo, DataStore, ExperimentMeta, StoreError

T0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
FIXED_EXPORT_TIME = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
META = ExperimentMeta(
    project_id="CH01", experiment_id="EXP02", operator="Ana", species="E. coli",
    strain="ATCC 25922", medium="MH agar",
)  # fmt: skip
PROFILE = {"name": "clear agar", "modes": [{"mode": "BL", "exposure_us": 5000, "gain_db": 0}]}


def frame(seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 4096, (120, 160), dtype=np.uint16)


@pytest.fixture
def store(tmp_data_root: Path) -> DataStore:
    s = DataStore(tmp_data_root)
    yield s  # type: ignore[misc]
    s.close()


def run_small_experiment(store: DataStore) -> int:
    store.add_user("Ana")
    store.add_user("Bram")
    store.add_user("Temp")
    store.deactivate_user("Temp")
    rows = build_plate_table(ConditionSet([DrugSpec("COL", [0, 2])], [0, 10], [3, 4]))
    exp_id = store.create_experiment(META, rows, PROFILE, created=T0)
    specs = store.plate_specs(exp_id)
    assert len(specs) == 8
    t = T0
    for i, spec in enumerate(specs):
        t += timedelta(minutes=1)
        if spec.seq == 3:
            store.skip_plate(spec.id, "plate cracked", "Ana")
            continue
        if spec.seq == 8:
            continue  # still pending
        frames = {"BL": frame(i)} if spec.seq != 5 else {"BL": frame(i), "DF": frame(100 + i)}
        ids = store.save_capture(spec.id, frames, CaptureInfo(5000, 0, captured_at=t, simulated=True),
                                 calibration={"um_per_px": 33.0})  # fmt: skip
        cid = store.record_count(ids[0], 40 + i, ["merged"] if i == 1 else [], "1.0", "abc",
                                 0.5, created=t)  # fmt: skip
        if spec.seq == 2:
            store.add_correction(cid, "Bram", 44, added_points=[[1.0, 2.0]], time=t)
        if spec.seq == 4:  # retake: the newer capture is exported
            t += timedelta(seconds=30)
            ids2 = store.save_capture(
                spec.id, {"BL": frame(50)}, CaptureInfo(6000, 0, captured_at=t)
            )
            store.record_count(ids2[0], 77, [], "1.0", "abc", created=t)
    return exp_id


def test_files_written_where_expected(store: DataStore) -> None:
    exp_id = run_small_experiment(store)
    folder = store.root / "Ana" / "CH01" / "EXP02"
    names = sorted(p.name for p in folder.iterdir())
    assert "experiment.json" in names
    assert "CH01_EXP02_COL_C0_T0_D3_R1.tiff" in names
    assert "CH01_EXP02_COL_C0_T0_D4_R1.json" in names
    assert "CH01_EXP02_COL_C1_T0_D4_R1_2.tiff" in names  # retake of seq 4
    assert "CH01_EXP02_COL_C0_T10_D3_R1_dark.tiff" in names  # second mode of seq 5
    assert all(verify_image(p) for p in folder.glob("*.tiff"))
    doc = json.loads((folder / "experiment.json").read_text("utf-8"))
    assert [p["status"] for p in doc["plates"]] == ["imaged", "imaged", "skipped", "imaged",
                                                    "imaged", "imaged", "imaged", "pending"]  # fmt: skip
    sc = read_sidecar(folder / "CH01_EXP02_COL_C0_T0_D4_R1.json")
    assert sc["analysis"][0]["auto_count"] == 41
    assert sc["corrections"][0]["corrected_count"] == 44
    assert store.next_pending(exp_id).seq == 8  # type: ignore[union-attr]


def test_events_logged(store: DataStore) -> None:
    run_small_experiment(store)
    kinds = [e.kind for e in store.events()]
    assert kinds.count("capture") == 7
    assert kinds.count("skip") == 1
    assert "experiment_created" in kinds and "correction" in kinds
    lines = (store.root / "events.jsonl").read_text("utf-8").splitlines()
    assert len(lines) == len(kinds)
    skip = next(json.loads(line) for line in lines if '"skip"' in line)
    assert (skip["experiment_id"], skip["seq"], skip["details"]) == (
        "EXP02",
        3,
        {"reason": "plate cracked"},
    )


def test_export_content(store: DataStore) -> None:
    exp_id = run_small_experiment(store)
    rows = store.export_rows(exp_id)
    by_seq = {r.seq: r for r in rows}
    assert len(rows) == 8
    assert by_seq[2].final_count == 44 and by_seq[2].reviewed_by == "Bram"
    assert by_seq[3].status == "skipped" and by_seq[3].skip_reason == "plate cracked"
    assert by_seq[4].auto_count == 77 and by_seq[4].image_file.endswith("_2.tiff")
    assert by_seq[8].status == "pending" and by_seq[8].auto_count is None
    path = store.export_csv(exp_id, exported_at=FIXED_EXPORT_TIME)
    assert path.name == "CH01_EXP02_export_20261221T080000Z.csv"
    assert "# imaging_profile: name=clear agar" in path.read_text("utf-8")


def test_delete_db_reindex_identical_export(store: DataStore, tmp_path: Path) -> None:
    exp_id = run_small_experiment(store)
    before = store.export_csv(exp_id, tmp_path / "before.csv", FIXED_EXPORT_TIME).read_text("utf-8")
    users_before = store.list_users(include_inactive=True)
    active_before = store.list_users()
    n_events = len(store.events())
    root = store.root
    store.close()
    (root / "colcount.sqlite").unlink()
    for extra in ("colcount.sqlite-wal", "colcount.sqlite-shm"):
        (root / extra).unlink(missing_ok=True)

    rebuilt = DataStore.reindex(root)
    try:
        new_id = rebuilt.find_experiment("CH01", "EXP02")
        assert new_id is not None
        after = rebuilt.export_csv(new_id, tmp_path / "after.csv", FIXED_EXPORT_TIME).read_text(
            "utf-8"
        )
        assert after == before
        assert rebuilt.list_users(include_inactive=True) == users_before
        assert rebuilt.list_users() == active_before
        # Reindex replays the log without appending to it.
        assert len(rebuilt.events()) == n_events + 1  # + the export just made
        assert len((root / "events.jsonl").read_text("utf-8").splitlines()) == n_events + 1
        assert {e.plate_spec_id is not None for e in rebuilt.events("skip")} == {True}
    finally:
        rebuilt.close()


def test_reindex_keeps_backup_and_tolerates_junk(store: DataStore, tmp_path: Path) -> None:
    exp_id = run_small_experiment(store)
    before = store.export_csv(exp_id, tmp_path / "b.csv", FIXED_EXPORT_TIME).read_text("utf-8")
    root = store.root
    store.close()
    folder = root / "Ana" / "CH01" / "EXP02"
    (folder / "notes.json").write_text("{not json", encoding="utf-8")
    shutil.copy(folder / "experiment.json", root / "stray.json")
    rebuilt = DataStore.reindex(root)
    try:
        assert (root / "colcount.sqlite.bak").exists()
        after = rebuilt.export_csv(rebuilt.find_experiment("CH01", "EXP02") or -1,
                                   tmp_path / "a.csv", FIXED_EXPORT_TIME).read_text("utf-8")  # fmt: skip
        assert after == before
    finally:
        rebuilt.close()


def test_cli_reindex(store: DataStore, capsys: pytest.CaptureFixture[str]) -> None:
    from colcount.app.cli import main

    run_small_experiment(store)
    root = store.root
    store.close()
    assert main(["reindex", "--data-root", str(root)]) == 0
    assert "1 experiments, 8 images" in capsys.readouterr().out
    import logging

    for h in list(logging.getLogger().handlers):
        if getattr(h, "_colcount_handler", False):
            logging.getLogger().removeHandler(h)
            h.close()


def test_store_rejects_bad_input(store: DataStore) -> None:
    rows = build_plate_table(ConditionSet([DrugSpec("COL", [1])], [0], [1]))
    with pytest.raises(StoreError, match="empty"):
        store.create_experiment(META, [])
    exp_id = store.create_experiment(META, rows)
    with pytest.raises(StoreError, match="already exists"):
        store.create_experiment(META, rows)
    spec = store.plate_specs(exp_id)[0]
    with pytest.raises(StoreError, match="reason"):
        store.skip_plate(spec.id, "  ", "Ana")
    with pytest.raises(StoreError, match="no frames"):
        store.save_capture(spec.id, {}, CaptureInfo(1000, 0))
    with pytest.raises(ValueError):
        ExperimentMeta("P", "E", "")


# ------------------------------------------------------------- 5.7 reassign
def test_reassign_renames_logs_and_exports(store: DataStore, tmp_path: Path) -> None:
    exp_id = run_small_experiment(store)
    specs = {sp.seq: sp for sp in store.plate_specs(exp_id)}
    # Plate 5 (two modes) was really plate 8, which is still pending.
    new_names = store.reassign_images(specs[5].id, specs[8].id, "Bram")
    assert new_names == [
        "CH01_EXP02_COL_C1_T10_D4_R1.tiff",
        "CH01_EXP02_COL_C1_T10_D4_R1_dark.tiff",
    ]
    folder = store.root / "Ana" / "CH01" / "EXP02"
    assert not (folder / "CH01_EXP02_COL_C0_T10_D3_R1.tiff").exists()
    assert all(
        (folder / n).exists() and (folder / n).with_suffix(".json").exists() for n in new_names
    )
    assert all(verify_image(folder / n) for n in new_names)
    sc = read_sidecar(folder / "CH01_EXP02_COL_C1_T10_D4_R1.json")
    assert sc["plate"]["seq"] == 8
    assert sc["history"][-1]["old_file"] == "CH01_EXP02_COL_C0_T10_D3_R1.tiff"
    [ev] = store.events("reassign")
    assert ev.details["files"][0]["old"] == "CH01_EXP02_COL_C0_T10_D3_R1.tiff"
    rows = {r.seq: r for r in store.export_rows(exp_id)}
    assert rows[5].status == "pending" and rows[5].auto_count is None
    assert rows[8].status == "imaged" and rows[8].auto_count == 44
    assert rows[8].image_file == "CH01_EXP02_COL_C1_T10_D4_R1.tiff"
    before = store.export_csv(exp_id, tmp_path / "b.csv", FIXED_EXPORT_TIME).read_text("utf-8")
    root = store.root
    store.close()
    rebuilt = DataStore.reindex(root)
    try:
        new_id = rebuilt.find_experiment("CH01", "EXP02") or -1
        assert (
            rebuilt.export_csv(new_id, tmp_path / "a.csv", FIXED_EXPORT_TIME).read_text("utf-8")
            == before
        )
    finally:
        rebuilt.close()


def test_reassign_rules(store: DataStore) -> None:
    exp_id = run_small_experiment(store)
    specs = {sp.seq: sp for sp in store.plate_specs(exp_id)}
    with pytest.raises(StoreError, match="not pending"):
        store.reassign_images(specs[1].id, specs[2].id, "Ana")
    with pytest.raises(StoreError, match="no images"):
        store.reassign_images(specs[3].id, specs[8].id, "Ana")

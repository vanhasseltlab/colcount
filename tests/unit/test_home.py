"""Build plan 5.8 and 10.3: Home screen status model and backup marker."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from colcount.app.home import BACKUP_MARKER, backup_time, home_status
from colcount.app.run_controller import RUN_STATE_FILE
from colcount.calibration.record import CalibrationRecord
from colcount.data.plate_table import ConditionSet, DrugSpec, build_plate_table
from colcount.data.store import CaptureInfo, DataStore, ExperimentMeta
from colcount.devices.manager import Devices
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
GB = 1_000_000_000


def disk(free_gb: float):  # type: ignore[no-untyped-def]
    return lambda _p: (1000 * GB, 0, int(free_gb * GB))


def test_fresh_data_root(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        st = home_status(store, None, NOW, disk(500))
        levels = {i.name: (i.level, i.text) for i in st.items}
        assert levels["camera"] == ("error", "not connected")
        assert levels["calibration"] == ("error", "never calibrated")
        assert levels["disk"] == ("ok", "500 GB free")
        assert levels["backup"] == ("warn", "no backup marker")
        assert st.recent == [] and st.resumable == [] and st.banner is None
    finally:
        store.close()


def test_simulated_devices_calibration_and_disk(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    devices = Devices(SimCamera(), SimController(), True, True)
    try:
        store.save_calibration(
            CalibrationRecord(
                "box", 33.0, ((0, 0), (1, 0), (0, 1)), created=NOW - timedelta(hours=5)
            )
        )
        st = home_status(store, devices, NOW, disk(20))
        assert st.item("camera").level == "warn" and st.item("camera").text == "simulated"
        assert st.item("calibration").text == "calibrated 5 h ago"
        assert st.item("calibration").level == "ok"
        assert st.item("disk").level == "warn"
        assert home_status(store, devices, NOW, disk(1)).item("disk").level == "error"
        old = home_status(store, devices, NOW + timedelta(days=10), disk(100))
        assert old.item("calibration").level == "warn"
        assert st.banner
    finally:
        store.close()


def test_recent_and_resumable(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        rows = build_plate_table(ConditionSet([DrugSpec("COL", [0, 1])], [0], [3]))
        e1 = store.create_experiment(
            ExperimentMeta("P", "OLD", "Ana"), rows, created=NOW - timedelta(days=2)
        )
        e2 = store.create_experiment(ExperimentMeta("P", "NEW", "Bram"), rows, created=NOW)
        spec = store.plate_specs(e2)[0]
        store.save_capture(spec.id, {"BL": np.zeros((10, 10), np.uint16)}, CaptureInfo(1, 0))
        folder = tmp_data_root / "Bram" / "P" / "NEW"
        (folder / RUN_STATE_FILE).write_text("{}", "utf-8")
        st = home_status(store, None, NOW, disk(100))
        assert [r.experiment_id for r in st.recent] == ["NEW", "OLD"]
        assert [(r.n_plates, r.n_done) for r in st.recent] == [(2, 1), (2, 0)]
        assert [r.experiment_db_id for r in st.resumable] == [e2]
        assert st.recent[0].title == "P NEW (Bram)"
        assert e1 != e2
    finally:
        store.close()


def test_backup_marker(tmp_data_root: Path) -> None:
    assert backup_time(tmp_data_root) is None
    marker = tmp_data_root / BACKUP_MARKER
    marker.write_text("2026-12-20T08:00:00+00:00\n", "utf-8")
    assert backup_time(tmp_data_root) == datetime(2026, 12, 20, 8, tzinfo=UTC)
    marker.write_text("2026-12-20T08:00:00\n", "utf-8")  # naive -> UTC
    assert backup_time(tmp_data_root) == datetime(2026, 12, 20, 8, tzinfo=UTC)
    marker.write_text("", "utf-8")  # empty: file time
    t = (NOW - timedelta(days=9)).timestamp()
    os.utime(marker, (t, t))
    assert backup_time(tmp_data_root) == NOW - timedelta(days=9)
    store = DataStore(tmp_data_root)
    try:
        item = home_status(store, None, NOW, disk(100)).item("backup")
        assert (item.level, item.text) == ("warn", "last backup 9 days ago")
        marker.write_text(NOW.isoformat(), "utf-8")
        item = home_status(store, None, NOW + timedelta(hours=3), disk(100)).item("backup")
        assert (item.level, item.text) == ("ok", "last backup 3 h ago")
    finally:
        store.close()

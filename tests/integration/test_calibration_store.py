"""Build plan 3.7: calibration record storage and history (survives reindex)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from colcount.calibration.record import CalibrationRecord
from colcount.data.store import DataStore

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def record(days: int, um: float, device: str = "revC-1", **kw: object) -> CalibrationRecord:
    return CalibrationRecord(
        device_id=device,
        um_per_px=um,
        fiducials_px=((254.0, 305.4), (3769.1, 305.4), (254.0, 2729.6)),
        focus_reference=1234.5,
        created=T0 + timedelta(days=days),
        **kw,  # type: ignore[arg-type]
    )


def test_history_newest_first(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    try:
        a = store.save_calibration(record(0, 33.0))
        b = store.save_calibration(record(7, 33.05))
        store.save_calibration(record(3, 31.0, device="other"))
        assert a.db_id is not None and b.db_id is not None
        hist = store.calibrations("revC-1")
        assert [c.um_per_px for c in hist] == [33.05, 33.0]
        assert store.latest_calibration("revC-1") == b
        assert len(store.calibrations()) == 3
        assert store.latest_calibration("nope") is None
        assert len(store.events("calibration")) == 3
    finally:
        store.close()


def test_round_trip_dict() -> None:
    r = record(1, 33.2, flat_fields={"BL": {"dark": "x", "gain": "y"}}, notes="after moving")
    assert CalibrationRecord.from_dict(r.to_dict()) == r
    with pytest.raises(ValueError):
        CalibrationRecord.from_dict({"schema": "other"})


def test_flat_field_files_and_reindex(tmp_data_root: Path) -> None:
    store = DataStore(tmp_data_root)
    dark = np.full((30, 40), 20, np.uint16)
    gain = np.linspace(0.9, 1.1, 1200, dtype=np.float32).reshape(30, 40)
    paths = store.save_flat_field("20261201", "BL", dark, gain)
    saved = store.save_calibration(record(0, 33.0, flat_fields={"BL": paths}))
    loaded = store.load_flat_field(saved, "BL")
    assert loaded is not None
    assert np.array_equal(loaded[0], dark)
    assert np.array_equal(loaded[1], gain)
    assert store.load_flat_field(saved, "DF") is None
    store.close()
    (tmp_data_root / "colcount.sqlite").unlink()
    rebuilt = DataStore.reindex(tmp_data_root)
    try:
        latest = rebuilt.latest_calibration("revC-1")
        assert latest is not None
        assert latest.um_per_px == 33.0
        assert latest.flat_fields == {"BL": paths}
        assert latest.created == saved.created
    finally:
        rebuilt.close()

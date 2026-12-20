"""Build plan 2.1: schema, migrations, round trip; 2.2: users."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select

from colcount.data import users
from colcount.data.db import Database, make_engine, upgrade
from colcount.data.models import (
    Base,
    Calibration,
    Correction,
    Count,
    Event,
    Experiment,
    ImagingProfile,
    LayoutTemplate,
    PlateImage,
    PlateSpec,
    Project,
    User,
)

TABLES = {
    "users", "projects", "experiments", "plate_specs", "plate_images", "counts",
    "corrections", "imaging_profiles", "calibrations", "layout_templates", "events",
}  # fmt: skip


def test_create_empty_db_and_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite"
    upgrade(path)
    engine = make_engine(path)
    assert set(inspect(engine).get_table_names()) >= TABLES
    upgrade(path)  # idempotent
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    engine.dispose()


def test_migrations_match_models(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite"
    upgrade(path)
    engine = make_engine(path)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == []


def test_insert_one_of_each_round_trip(tmp_path: Path) -> None:
    db = Database(tmp_path / "x.sqlite")
    t = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    with db.session() as s:
        s.add(User(name="Ana"))
        prof = ImagingProfile(name="clear agar", definition={"modes": [{"mode": "BL"}]})
        cal = Calibration(device_id="revC-1", um_per_px=33.1, fiducials=[[1, 2], [3, 4], [5, 6]])
        s.add_all([prof, cal, LayoutTemplate(name="spread", kind="spread")])
        s.flush()
        exp = Experiment(
            experiment_id="EXP02", project=Project(project_id="CH01"), operator="Ana",
            imaging_profile_id=prof.id, folder="Ana/CH01/EXP02",
        )  # fmt: skip
        spec = PlateSpec(seq=1, drug="COL", concentration=2.0, concentration_code=1,
                         time_point_h=10, dilution_exp=4)  # fmt: skip
        exp.plates.append(spec)
        img = PlateImage(plate_spec=spec, mode="BL", path="Ana/CH01/EXP02/a.tiff", checksum="x",
                         captured_at=t, exposure_us=5000, gain_db=0, calibration_id=cal.id)  # fmt: skip
        count = Count(plate_image=img, algorithm_version="1.0", params_hash="h", auto_count=57,
                      flags=["merged"])  # fmt: skip
        Correction(count=count, user="Ana", corrected_count=59, added_points=[[1.0, 2.0]])
        s.add(exp)
        s.add(Event(kind="capture", user="Ana", details={"file": "a.tiff"}))
    db.dispose()

    db = Database(tmp_path / "x.sqlite")
    with db.session() as s:
        exp = s.scalars(select(Experiment)).one()
        assert exp.project.project_id == "CH01"
        spec = exp.plates[0]
        img = spec.images[0]
        assert img.captured_at.replace(tzinfo=UTC) == t
        c = img.counts[0]
        assert (c.auto_count, c.flags) == (57, ["merged"])
        assert c.corrections[0].corrected_count == 59
        assert c.corrections[0].added_points == [[1.0, 2.0]]
        assert s.scalars(select(Event)).one().details == {"file": "a.tiff"}
        assert s.get(Calibration, img.calibration_id).um_per_px == pytest.approx(33.1)  # type: ignore[union-attr]
    db.dispose()


def test_foreign_keys_enforced(tmp_path: Path) -> None:
    from sqlalchemy.exc import IntegrityError

    db = Database(tmp_path / "x.sqlite")
    with pytest.raises(IntegrityError), db.session() as s:
        s.add(PlateSpec(experiment_id=999, seq=1))
    db.dispose()


# ------------------------------------------------------------------ 2.2 users
def test_users_list_add_deactivate(tmp_path: Path) -> None:
    db = Database(tmp_path / "x.sqlite")
    with db.session() as s:
        users.add_user(s, "  Bram   de Vries ")
        users.add_user(s, "Ana")
        assert [u.name for u in users.list_users(s)] == ["Ana", "Bram de Vries"]
        with pytest.raises(users.UserError, match="already exists"):
            users.add_user(s, "ana")
        with pytest.raises(users.UserError, match="empty"):
            users.add_user(s, "   ")
        users.deactivate_user(s, "Ana")
        assert [u.name for u in users.list_users(s)] == ["Bram de Vries"]
        assert len(users.list_users(s, include_inactive=True)) == 2
        users.add_user(s, "Ana")  # reactivates
        assert [u.name for u in users.list_users(s)] == ["Ana", "Bram de Vries"]
        with pytest.raises(users.UserError, match="no user"):
            users.deactivate_user(s, "Zoe")
    db.dispose()

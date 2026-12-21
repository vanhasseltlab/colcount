"""SQLite schema (build plan 2.1, architecture §3.5).

The database is an index for speed and queries. The source of truth is the
files in the data root: ``experiment.json`` per experiment folder and the
TIFF + JSON sidecar per image (see :mod:`colcount.data.store` and
``colcount reindex``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}  # noqa: RUF012


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")


class ImagingProfile(Base):
    __tablename__ = "imaging_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    definition: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Calibration(Base):
    __tablename__ = "calibrations"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(String(100))
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    um_per_px: Mapped[float] = mapped_column(Float)
    fiducials: Mapped[list[Any]] = mapped_column(default=list)
    focus_reference: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: Version of the focus score in ``focus_reference`` (see calibration.focus).
    focus_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    flat_fields: Mapped[dict[str, Any]] = mapped_column(default=dict)


class LayoutTemplate(Base):
    __tablename__ = "layout_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[str] = mapped_column(String(20))  # spread | grid | spiral
    definition: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Experiment(Base):
    __tablename__ = "experiments"
    __table_args__ = (UniqueConstraint("project_id", "experiment_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    experiment_id: Mapped[str] = mapped_column(String(100))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    operator: Mapped[str] = mapped_column(String(100))
    species: Mapped[str] = mapped_column(String(200), default="")
    strain: Mapped[str] = mapped_column(String(200), default="")
    count_type: Mapped[str] = mapped_column(String(10), default="CFU")
    medium: Mapped[str] = mapped_column(String(200), default="")
    concentration_unit: Mapped[str] = mapped_column(String(20), default="mg/L")
    imaging_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("imaging_profiles.id"), nullable=True
    )
    layout: Mapped[str] = mapped_column(String(20), default="spread")
    #: GridLayout.to_dict() for spot plates, None for spread plates.
    layout_definition: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    review_mode: Mapped[str] = mapped_column(String(20), default="flagged")
    status: Mapped[str] = mapped_column(String(20), default="setup")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    notes: Mapped[str] = mapped_column(Text, default="")
    folder: Mapped[str] = mapped_column(String(400))  # relative to the data root

    project: Mapped[Project] = relationship()
    plates: Mapped[list[PlateSpec]] = relationship(
        back_populates="experiment", order_by="PlateSpec.seq", cascade="all, delete-orphan"
    )


class PlateSpec(Base):
    __tablename__ = "plate_specs"
    __table_args__ = (UniqueConstraint("experiment_id", "seq"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    experiment_id: Mapped[int] = mapped_column(ForeignKey("experiments.id"))
    seq: Mapped[int] = mapped_column(Integer)
    drug: Mapped[str] = mapped_column(String(100), default="")
    concentration: Mapped[float] = mapped_column(Float, default=0.0)
    concentration_code: Mapped[int] = mapped_column(Integer, default=0)
    time_point_h: Mapped[float] = mapped_column(Float, default=0.0)
    dilution_exp: Mapped[int] = mapped_column(Integer, default=0)
    volume_ul: Mapped[float] = mapped_column(Float, default=100.0)
    replicate_id: Mapped[str] = mapped_column(String(20), default="1")
    comment: Mapped[str] = mapped_column(Text, default="")
    region: Mapped[str | None] = mapped_column(String(50), nullable=True)  # grid spot / sector
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|imaged|skipped
    skip_reason: Mapped[str] = mapped_column(Text, default="")

    experiment: Mapped[Experiment] = relationship(back_populates="plates")
    images: Mapped[list[PlateImage]] = relationship(
        back_populates="plate_spec", cascade="all, delete-orphan"
    )


class PlateImage(Base):
    __tablename__ = "plate_images"
    id: Mapped[int] = mapped_column(primary_key=True)
    plate_spec_id: Mapped[int] = mapped_column(ForeignKey("plate_specs.id"))
    mode: Mapped[str] = mapped_column(String(20))
    primary: Mapped[bool] = mapped_column(Boolean, default=True)  # first mode of the profile
    path: Mapped[str] = mapped_column(String(400), unique=True)  # relative to the data root
    checksum: Mapped[str] = mapped_column(String(80))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    exposure_us: Mapped[float] = mapped_column(Float)
    gain_db: Mapped[float] = mapped_column(Float)
    light: Mapped[str] = mapped_column(String(20), default="")
    calibration_id: Mapped[int | None] = mapped_column(ForeignKey("calibrations.id"), nullable=True)
    drift_warnings: Mapped[list[Any]] = mapped_column(default=list)

    plate_spec: Mapped[PlateSpec] = relationship(back_populates="images")
    counts: Mapped[list[Count]] = relationship(
        back_populates="plate_image", cascade="all, delete-orphan", order_by="Count.id"
    )


class Count(Base):
    __tablename__ = "counts"
    id: Mapped[int] = mapped_column(primary_key=True)
    plate_image_id: Mapped[int] = mapped_column(ForeignKey("plate_images.id"))
    region: Mapped[str] = mapped_column(String(50), default="plate")
    algorithm_version: Mapped[str] = mapped_column(String(50))
    params_hash: Mapped[str] = mapped_column(String(80))
    auto_count: Mapped[int] = mapped_column(Integer)
    flags: Mapped[list[Any]] = mapped_column(default=list)
    colony_table_path: Mapped[str | None] = mapped_column(String(400), nullable=True)
    runtime_s: Mapped[float] = mapped_column(Float, default=0.0)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    plate_image: Mapped[PlateImage] = relationship(back_populates="counts")
    corrections: Mapped[list[Correction]] = relationship(
        back_populates="count", cascade="all, delete-orphan", order_by="Correction.id"
    )


class Correction(Base):
    __tablename__ = "corrections"
    id: Mapped[int] = mapped_column(primary_key=True)
    count_id: Mapped[int] = mapped_column(ForeignKey("counts.id"))
    user: Mapped[str] = mapped_column(String(100))
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    added_points: Mapped[list[Any]] = mapped_column(default=list)
    removed_points: Mapped[list[Any]] = mapped_column(default=list)
    corrected_count: Mapped[int] = mapped_column(Integer)
    override_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment: Mapped[str] = mapped_column(Text, default="")

    count: Mapped[Count] = relationship(back_populates="corrections")


class Event(Base):
    """Append-only log of what happened (captures, skips, reassignments, exports...)."""

    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    kind: Mapped[str] = mapped_column(String(40))
    experiment_id: Mapped[int | None] = mapped_column(ForeignKey("experiments.id"), nullable=True)
    plate_spec_id: Mapped[int | None] = mapped_column(ForeignKey("plate_specs.id"), nullable=True)
    user: Mapped[str] = mapped_column(String(100), default="")
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)

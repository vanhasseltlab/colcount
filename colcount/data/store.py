"""Data store: the one place that writes experiments, images, counts and events.

Every write goes to the files first (``experiment.json`` per experiment folder,
TIFF + sidecar per image, ``events.jsonl`` in the data root) and then to the
SQLite index, so :meth:`DataStore.reindex` can rebuild the database from the
files alone (build plan 2.8).

Data root layout::

    colcount.sqlite             index (rebuildable)
    events.jsonl                append-only event log
    logs/                       application log
    {operator}/{PROJ}/{EXP}/
        experiment.json         metadata + plate table + plate status
        PROJ_EXP_DRUG_C1_T2_D4_R1.tiff / .json
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import tifffile
from numpy.typing import NDArray
from sqlalchemy import select
from sqlalchemy.orm import Session

from colcount.calibration.record import CalibrationRecord
from colcount.data import imageio, naming, users
from colcount.data.db import DB_FILENAME, Database
from colcount.data.export import ExportHeader, ExportRow, format_export
from colcount.data.models import (
    Calibration,
    Correction,
    Count,
    Event,
    Experiment,
    ImagingProfile,
    PlateImage,
    PlateSpec,
    Project,
)
from colcount.data.plate_table import PlateRow
from colcount.version import get_version

log = logging.getLogger(__name__)

EXPERIMENT_FILE = "experiment.json"
EVENTS_FILE = "events.jsonl"
CALIBRATION_DIR = "calibrations"
EXPERIMENT_SCHEMA = "colcount.experiment"
EXPERIMENT_SCHEMA_VERSION = 1

#: File-name suffix for each extra mode (the first mode of a capture has none).
MODE_SUFFIX = {"BL": "bl", "DF": "dark", "TOP": "top"}


class StoreError(RuntimeError):
    pass


def iso(dt: datetime) -> str:
    """ISO 8601 in UTC; naive datetimes (as SQLite returns them) are taken as UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def parse_iso(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def now_utc() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ExperimentMeta:
    project_id: str
    experiment_id: str
    operator: str
    species: str = ""
    strain: str = ""
    count_type: str = "CFU"
    medium: str = ""
    concentration_unit: str = "mg/L"
    layout: str = "spread"
    review_mode: str = "flagged"
    notes: str = ""

    def __post_init__(self) -> None:
        for name in ("project_id", "experiment_id", "operator"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} is required")
        if self.count_type not in ("CFU", "PFU"):
            raise ValueError("count_type must be CFU or PFU")


@dataclass(frozen=True)
class CaptureInfo:
    exposure_us: float
    gain_db: float
    light: str = ""
    captured_at: datetime = field(default_factory=now_utc)
    frames_averaged: int = 1
    camera: Mapping[str, Any] = field(default_factory=dict)
    firmware: str = ""
    simulated: bool = False


class DataStore:
    def __init__(self, data_root: Path, *, migrate: bool = True) -> None:
        self.root = data_root
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.root / DB_FILENAME, migrate=migrate)
        self._log_to_file = True

    def close(self) -> None:
        self.db.dispose()

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self.db.session() as s:
            yield s

    # ------------------------------------------------------------ events
    def _event(
        self,
        s: Session,
        kind: str,
        exp: Experiment | None = None,
        spec: PlateSpec | None = None,
        user: str = "",
        details: Mapping[str, Any] | None = None,
        time: datetime | None = None,
    ) -> None:
        time = time or now_utc()
        details = dict(details or {})
        s.add(
            Event(
                time=time,
                kind=kind,
                experiment_id=exp.id if exp else None,
                plate_spec_id=spec.id if spec else None,
                user=user,
                details=details,
            )
        )
        if not self._log_to_file:
            return
        record = {
            "time": iso(time),
            "kind": kind,
            "project_id": exp.project.project_id if exp else None,
            "experiment_id": exp.experiment_id if exp else None,
            "seq": spec.seq if spec else None,
            "user": user,
            "details": details,
        }
        with open(self.root / EVENTS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def log_event(
        self,
        kind: str,
        experiment_db_id: int | None = None,
        user: str = "",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """Record an event from outside the store (exports, calibration screens...)."""
        with self.session() as s:
            exp = s.get(Experiment, experiment_db_id) if experiment_db_id is not None else None
            self._event(s, kind, exp, None, user, details)

    def events(self, kind: str | None = None) -> list[Event]:
        with self.session() as s:
            q = select(Event).order_by(Event.id)
            if kind:
                q = q.where(Event.kind == kind)
            return list(s.scalars(q))

    # ------------------------------------------------------------- users
    def add_user(self, name: str) -> str:
        with self.session() as s:
            u = users.add_user(s, name)
            self._event(s, "user_added", user=u.name)
            return u.name

    def deactivate_user(self, name: str) -> None:
        with self.session() as s:
            u = users.deactivate_user(s, name)
            self._event(s, "user_deactivated", user=u.name)

    def list_users(self, include_inactive: bool = False) -> list[str]:
        with self.session() as s:
            return [u.name for u in users.list_users(s, include_inactive)]

    # ------------------------------------------------------- experiments
    def create_experiment(
        self,
        meta: ExperimentMeta,
        rows: Sequence[PlateRow],
        profile: Mapping[str, Any] | None = None,
        created: datetime | None = None,
        layout: Mapping[str, Any] | None = None,
    ) -> int:
        """Create the experiment folder, ``experiment.json`` and DB rows; returns the DB id.

        ``layout`` is a ``GridLayout.to_dict()`` for spot plates.
        """
        if not rows:
            raise StoreError("the plate table is empty")
        seqs = [r.seq for r in rows]
        if sorted(seqs) != list(range(1, len(rows) + 1)):
            raise StoreError("plate rows must be numbered 1..N (use number_rows)")
        with self.session() as s:
            exp = self._insert_experiment(s, meta, rows, profile, created or now_utc())
            exp.layout_definition = dict(layout) if layout else None
            self._write_experiment_json(exp)
            self._event(s, "experiment_created", exp, user=meta.operator,
                        details={"plates": len(rows)})  # fmt: skip
            return exp.id

    def _insert_experiment(
        self,
        s: Session,
        meta: ExperimentMeta,
        rows: Sequence[PlateRow] | Sequence[Mapping[str, Any]],
        profile: Mapping[str, Any] | None,
        created: datetime,
        status: str = "setup",
    ) -> Experiment:
        project = s.scalar(select(Project).where(Project.project_id == meta.project_id))
        if project is None:
            project = Project(project_id=meta.project_id)
            s.add(project)
            s.flush()
        dup = s.scalar(
            select(Experiment).where(
                Experiment.project_id == project.id, Experiment.experiment_id == meta.experiment_id
            )
        )
        if dup is not None:
            raise StoreError(f"experiment {meta.project_id}/{meta.experiment_id} already exists")
        profile_row = self._profile_row(s, profile) if profile is not None else None
        folder = naming.experiment_folder(meta.operator, meta.project_id, meta.experiment_id)
        exp = Experiment(
            experiment_id=meta.experiment_id,
            project=project,
            operator=meta.operator,
            species=meta.species,
            strain=meta.strain,
            count_type=meta.count_type,
            medium=meta.medium,
            concentration_unit=meta.concentration_unit,
            imaging_profile_id=profile_row.id if profile_row else None,
            layout=meta.layout,
            review_mode=meta.review_mode,
            status=status,
            created=created,
            notes=meta.notes,
            folder=folder.as_posix(),
        )
        s.add(exp)
        for r in rows:
            d = asdict(r) if isinstance(r, PlateRow) else dict(r)
            exp.plates.append(
                PlateSpec(
                    seq=d["seq"],
                    drug=d["drug"],
                    concentration=d["concentration"],
                    concentration_code=d["concentration_code"],
                    time_point_h=d["time_point_h"],
                    dilution_exp=d["dilution_exp"],
                    volume_ul=d["volume_ul"],
                    replicate_id=str(d["replicate_id"]),
                    comment=d.get("comment", ""),
                    region=d.get("region"),
                    status=d.get("status", "pending"),
                    skip_reason=d.get("skip_reason", ""),
                )
            )
        s.flush()
        return exp

    @staticmethod
    def _profile_row(s: Session, profile: Mapping[str, Any]) -> ImagingProfile:
        """The stored snapshot of a profile definition.

        Rows are never changed, so an experiment always points at the settings
        it was run with. A name that already exists with other settings is
        stored as ``name (hash)``.
        """
        definition = dict(profile)
        name = str(definition.get("name", "unnamed"))
        row = s.scalar(select(ImagingProfile).where(ImagingProfile.name == name))
        if row is not None and row.definition == definition:
            return row
        if row is not None:
            digest = hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()[:8]
            name = f"{name} ({digest})"
            row = s.scalar(select(ImagingProfile).where(ImagingProfile.name == name))
            if row is not None:
                return row
        row = ImagingProfile(name=name, definition=definition)
        s.add(row)
        s.flush()
        return row

    def change_profile(self, experiment_db_id: int, profile: Mapping[str, Any], user: str) -> None:
        """Switch the imaging profile mid-experiment (build plan 7.5); logged as an event."""
        with self.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            if exp is None:
                raise StoreError(f"no experiment {experiment_db_id}")
            old = self._profile_dict(s, exp)
            row = self._profile_row(s, profile)
            if row.id == exp.imaging_profile_id:
                return
            exp.imaging_profile_id = row.id
            self._write_experiment_json(exp)
            self._event(s, "profile_change", exp, user=user,
                        details={"old": old, "new": dict(profile)})  # fmt: skip

    def set_layout(self, experiment_db_id: int, layout: Mapping[str, Any], user: str) -> None:
        """Save an edited spot layout (region editor, build plan 8.3); logged."""
        with self.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            if exp is None:
                raise StoreError(f"no experiment {experiment_db_id}")
            exp.layout_definition = dict(layout)
            self._write_experiment_json(exp)
            self._event(s, "layout_change", exp, user=user, details={"name": layout.get("name")})

    def layout_definition(self, experiment_db_id: int) -> dict[str, Any] | None:
        with self.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            if exp is None:
                raise StoreError(f"no experiment {experiment_db_id}")
            return dict(exp.layout_definition) if exp.layout_definition else None

    def experiment_dir(self, exp: Experiment) -> Path:
        return self.root / exp.folder

    def _experiment_meta(self, exp: Experiment) -> dict[str, Any]:
        return {
            "project_id": exp.project.project_id,
            "experiment_id": exp.experiment_id,
            "operator": exp.operator,
            "species": exp.species,
            "strain": exp.strain,
            "count_type": exp.count_type,
            "medium": exp.medium,
            "concentration_unit": exp.concentration_unit,
            "layout": exp.layout,
            "review_mode": exp.review_mode,
            "notes": exp.notes,
        }

    def _profile_dict(self, s: Session, exp: Experiment) -> dict[str, Any] | None:
        if exp.imaging_profile_id is None:
            return None
        p = s.get(ImagingProfile, exp.imaging_profile_id)
        return dict(p.definition) if p else None

    def _write_experiment_json(self, exp: Experiment) -> None:
        s = Session.object_session(exp)
        assert s is not None
        doc = {
            "schema": EXPERIMENT_SCHEMA,
            "schema_version": EXPERIMENT_SCHEMA_VERSION,
            "software_version": get_version(),
            **self._experiment_meta(exp),
            "status": exp.status,
            "created": iso(exp.created),
            "imaging_profile": self._profile_dict(s, exp),
            "layout_definition": exp.layout_definition,
            "plates": [
                {
                    "seq": p.seq,
                    "drug": p.drug,
                    "concentration": p.concentration,
                    "concentration_code": p.concentration_code,
                    "time_point_h": p.time_point_h,
                    "dilution_exp": p.dilution_exp,
                    "volume_ul": p.volume_ul,
                    "replicate_id": p.replicate_id,
                    "comment": p.comment,
                    "region": p.region,
                    "status": p.status,
                    "skip_reason": p.skip_reason,
                }
                for p in exp.plates
            ],
        }
        folder = self.experiment_dir(exp)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / EXPERIMENT_FILE
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def find_experiment(self, project_id: str, experiment_id: str) -> int | None:
        with self.session() as s:
            return s.scalar(
                select(Experiment.id)
                .join(Project)
                .where(Project.project_id == project_id, Experiment.experiment_id == experiment_id)
            )

    def plate_specs(self, experiment_db_id: int) -> list[PlateSpec]:
        with self.session() as s:
            return list(
                s.scalars(
                    select(PlateSpec)
                    .where(PlateSpec.experiment_id == experiment_db_id)
                    .order_by(PlateSpec.seq)
                )
            )

    def next_pending(self, experiment_db_id: int) -> PlateSpec | None:
        with self.session() as s:
            return s.scalar(
                select(PlateSpec)
                .where(PlateSpec.experiment_id == experiment_db_id, PlateSpec.status == "pending")
                .order_by(PlateSpec.seq)
                .limit(1)
            )

    def _spec(self, s: Session, spec_id: int) -> PlateSpec:
        spec = s.get(PlateSpec, spec_id)
        if spec is None:
            raise StoreError(f"no plate spec {spec_id}")
        return spec

    # ---------------------------------------------------------- captures
    def save_capture(
        self,
        spec_id: int,
        frames: Mapping[str, NDArray[np.uint16]],
        capture: CaptureInfo,
        profile: Mapping[str, Any] | None = None,
        calibration: Mapping[str, Any] | None = None,
        drift_warnings: Sequence[str] = (),
    ) -> list[int]:
        """Write one TIFF + sidecar per mode (first = primary) and mark the plate imaged."""
        if not frames:
            raise StoreError("no frames to save")
        with self.session() as s:
            spec = self._spec(s, spec_id)
            exp = spec.experiment
            stem = naming.plate_stem(
                exp.project.project_id, exp.experiment_id, spec.drug, spec.concentration_code,
                spec.time_point_h, spec.dilution_exp, spec.replicate_id,
            )  # fmt: skip
            if spec.region:
                stem += "_" + naming.sanitize_token(spec.region)
            modes = list(frames)
            suffixes = [""] + [
                MODE_SUFFIX.get(m.split()[0], naming.sanitize_token(m)) for m in modes[1:]
            ]
            paths = naming.plate_image_paths(
                self.root, exp.operator, exp.project.project_id, exp.experiment_id, stem, suffixes
            )
            ids: list[int] = []
            for i, (mode, path) in enumerate(zip(modes, paths, strict=True)):
                sidecar = {
                    "image": {"mode": mode, "primary": i == 0},
                    "capture": {
                        "captured_at": iso(capture.captured_at),
                        "exposure_us": capture.exposure_us,
                        "gain_db": capture.gain_db,
                        "light": capture.light or mode,
                        "frames_averaged": capture.frames_averaged,
                        "camera": dict(capture.camera),
                        "firmware": capture.firmware,
                        "simulated": capture.simulated,
                    },
                    "experiment": self._experiment_meta(exp),
                    "plate": self._plate_meta(spec),
                    "profile": dict(profile) if profile else self._profile_dict(s, exp),
                    "calibration": dict(calibration) if calibration else None,
                    "drift_warnings": list(drift_warnings),
                    "analysis": [],
                    "corrections": [],
                    "history": [],
                }
                sc = imageio.write_image(path, frames[mode], sidecar)
                img = PlateImage(
                    plate_spec=spec,
                    mode=mode,
                    primary=i == 0,
                    path=path.relative_to(self.root).as_posix(),
                    checksum=sc["image"]["pixel_sha256"],
                    captured_at=capture.captured_at,
                    exposure_us=capture.exposure_us,
                    gain_db=capture.gain_db,
                    light=capture.light or mode,
                    drift_warnings=list(drift_warnings),
                )
                s.add(img)
                s.flush()
                ids.append(img.id)
            spec.status = "imaged"
            spec.skip_reason = ""
            if exp.status == "setup":
                exp.status = "running"
            self._write_experiment_json(exp)
            self._event(s, "capture", exp, spec, exp.operator,
                        {"files": [p.name for p in paths], "modes": modes})  # fmt: skip
            return ids

    @staticmethod
    def _plate_meta(spec: PlateSpec) -> dict[str, Any]:
        return {
            "seq": spec.seq,
            "drug": spec.drug,
            "concentration": spec.concentration,
            "concentration_code": spec.concentration_code,
            "time_point_h": spec.time_point_h,
            "dilution_exp": spec.dilution_exp,
            "volume_ul": spec.volume_ul,
            "replicate_id": spec.replicate_id,
            "comment": spec.comment,
            "region": spec.region,
        }

    def skip_plate(self, spec_id: int, reason: str, user: str) -> None:
        if not reason.strip():
            raise StoreError("a skip needs a reason")
        with self.session() as s:
            spec = self._spec(s, spec_id)
            spec.status = "skipped"
            spec.skip_reason = reason.strip()
            self._write_experiment_json(spec.experiment)
            self._event(s, "skip", spec.experiment, spec, user, {"reason": spec.skip_reason})

    def reassign_images(self, from_spec_id: int, to_spec_id: int, user: str) -> list[str]:
        """Move the images of an imaged plate to a pending plate (build plan 5.7).

        For when the wrong plate was in the drawer: files are renamed to the
        target plate's name, sidecars get the new plate metadata and a history
        entry with the old name, the source plate becomes pending again.
        Returns the new file names.
        """
        with self.session() as s:
            src, dst = self._spec(s, from_spec_id), self._spec(s, to_spec_id)
            if src.experiment_id != dst.experiment_id:
                raise StoreError("both plates must belong to the same experiment")
            if src.status != "imaged" or not src.images:
                raise StoreError(f"plate {src.seq} has no images to reassign")
            if dst.status != "pending":
                raise StoreError(f"plate {dst.seq} is not pending")
            exp = src.experiment
            stem = naming.plate_stem(
                exp.project.project_id, exp.experiment_id, dst.drug, dst.concentration_code,
                dst.time_point_h, dst.dilution_exp, dst.replicate_id,
            )  # fmt: skip
            if dst.region:
                stem += "_" + naming.sanitize_token(dst.region)
            # Keep captures together: rename per capture time, primary first.
            captures: dict[str, list[PlateImage]] = {}
            for img in sorted(src.images, key=lambda i: (iso(i.captured_at), not i.primary, i.id)):
                captures.setdefault(iso(img.captured_at), []).append(img)
            moved: list[tuple[str, str]] = []
            for imgs in captures.values():
                suffixes = [""] + [MODE_SUFFIX.get(i.mode.split()[0], "x") for i in imgs[1:]]
                paths = naming.plate_image_paths(
                    self.root,
                    exp.operator,
                    exp.project.project_id,
                    exp.experiment_id,
                    stem,
                    suffixes,
                )
                for img, new in zip(imgs, paths, strict=True):
                    old = self.root / img.path
                    plate_meta = self._plate_meta(dst)
                    entry = {"time": iso(now_utc()), "kind": "reassigned", "user": user,
                             "old_file": old.name, "old_seq": src.seq}  # fmt: skip

                    def change(
                        sc: dict[str, Any],
                        plate: dict[str, Any] = plate_meta,
                        e: dict[str, Any] = entry,
                        name: str = new.name,
                    ) -> None:
                        sc["plate"] = plate
                        sc["image"]["file"] = name
                        sc["history"] = [*sc.get("history", []), e]

                    imageio.update_sidecar(old, change)
                    os.replace(old, new)
                    os.replace(imageio.sidecar_path(old), imageio.sidecar_path(new))
                    img.path = new.relative_to(self.root).as_posix()
                    img.plate_spec = dst
                    moved.append((old.name, new.name))
            src.status, dst.status = "pending", "imaged"
            s.flush()
            self._write_experiment_json(exp)
            self._event(s, "reassign", exp, dst, user,
                        {"from_seq": src.seq, "to_seq": dst.seq,
                         "files": [{"old": o, "new": n} for o, n in moved]})  # fmt: skip
            return [n for _, n in moved]

    def set_experiment_status(self, experiment_db_id: int, status: str) -> None:
        with self.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            if exp is None:
                raise StoreError(f"no experiment {experiment_db_id}")
            exp.status = status
            self._write_experiment_json(exp)
            self._event(s, "experiment_status", exp, details={"status": status})

    def image_path(self, image_id: int) -> Path:
        with self.session() as s:
            img = s.get(PlateImage, image_id)
            if img is None:
                raise StoreError(f"no image {image_id}")
            return self.root / img.path

    # ------------------------------------------------- counts/corrections
    def record_count(
        self,
        image_id: int,
        auto_count: int,
        flags: Sequence[str],
        algorithm_version: str,
        params_hash: str,
        runtime_s: float = 0.0,
        region: str = "plate",
        created: datetime | None = None,
        colonies: Sequence[Sequence[float]] | None = None,
    ) -> int:
        """Store an automatic count; ``colonies`` are ``(x, y, diameter_px)`` per colony.

        The colony positions go into the sidecar with the count, so review and
        COCO export work from the files alone.
        """
        created = created or now_utc()
        with self.session() as s:
            img = s.get(PlateImage, image_id)
            if img is None:
                raise StoreError(f"no image {image_id}")
            entry = {
                "region": region,
                "algorithm_version": algorithm_version,
                "params_hash": params_hash,
                "auto_count": int(auto_count),
                "flags": list(flags),
                "runtime_s": float(runtime_s),
                "created": iso(created),
            }
            if colonies is not None:
                entry["colonies"] = [[round(float(v), 2) for v in c[:3]] for c in colonies]
            imageio.update_sidecar(self.root / img.path, lambda sc: sc["analysis"].append(entry))
            count = Count(
                plate_image=img,
                region=region,
                algorithm_version=algorithm_version,
                params_hash=params_hash,
                auto_count=int(auto_count),
                flags=list(flags),
                runtime_s=float(runtime_s),
                created=created,
            )
            s.add(count)
            s.flush()
            return count.id

    def colony_points(self, count_id: int) -> list[tuple[float, float, float]]:
        """``(x, y, diameter_px)`` of the colonies found by one count (empty if not stored)."""
        with self.session() as s:
            count = s.get(Count, count_id)
            if count is None:
                raise StoreError(f"no count {count_id}")
            img = count.plate_image
            index = [c.id for c in img.counts].index(count.id)
            path = self.root / img.path
        sc = imageio.read_sidecar(imageio.sidecar_path(path))
        analysis = sc.get("analysis", [])
        if index >= len(analysis):
            return []
        return [(float(x), float(y), float(d)) for x, y, d in analysis[index].get("colonies", [])]

    def add_correction(
        self,
        count_id: int,
        user: str,
        corrected_count: int,
        override_count: int | None = None,
        added_points: Sequence[Sequence[float]] = (),
        removed_points: Sequence[Sequence[float]] = (),
        comment: str = "",
        time: datetime | None = None,
    ) -> int:
        time = time or now_utc()
        with self.session() as s:
            count = s.get(Count, count_id)
            if count is None:
                raise StoreError(f"no count {count_id}")
            img = count.plate_image
            index = [c.id for c in img.counts].index(count.id)
            entry = {
                "analysis_index": index,
                "region": count.region,
                "user": user,
                "time": iso(time),
                "corrected_count": int(corrected_count),
                "override_count": override_count,
                "added_points": [list(p) for p in added_points],
                "removed_points": [list(p) for p in removed_points],
                "comment": comment,
            }
            imageio.update_sidecar(self.root / img.path, lambda sc: sc["corrections"].append(entry))
            corr = Correction(
                count=count,
                user=user,
                time=time,
                corrected_count=int(corrected_count),
                override_count=override_count,
                added_points=entry["added_points"],
                removed_points=entry["removed_points"],
                comment=comment,
            )
            s.add(corr)
            spec = img.plate_spec
            self._event(s, "correction", spec.experiment, spec, user,
                        {"count": count.auto_count, "corrected": corrected_count,
                         "override": override_count})  # fmt: skip
            s.flush()
            return corr.id

    # ------------------------------------------------------- calibration
    def save_flat_field(
        self, stamp: str, mode: str, dark: NDArray[Any], gain: NDArray[np.float32]
    ) -> dict[str, str]:
        """Store a dark frame and gain map; returns paths relative to the data root."""
        folder = self.root / CALIBRATION_DIR / naming.sanitize_token(stamp)
        folder.mkdir(parents=True, exist_ok=True)
        token = naming.sanitize_token(mode)
        paths = {"dark": folder / f"{token}_dark.tiff", "gain": folder / f"{token}_gain.tiff"}
        tifffile.imwrite(paths["dark"], np.asarray(dark), compression="zlib")
        tifffile.imwrite(paths["gain"], np.asarray(gain, dtype=np.float32), compression="zlib")
        return {k: p.relative_to(self.root).as_posix() for k, p in paths.items()}

    def load_flat_field(
        self, record: CalibrationRecord, mode: str
    ) -> tuple[NDArray[Any], NDArray[np.float32]] | None:
        entry = record.flat_fields.get(mode)
        if not entry:
            return None
        dark = tifffile.imread(self.root / entry["dark"])
        gain = tifffile.imread(self.root / entry["gain"]).astype(np.float32)
        return dark, gain

    def save_calibration(self, record: CalibrationRecord) -> CalibrationRecord:
        """Store a calibration (file first, then index); returns it with its id."""
        folder = self.root / CALIBRATION_DIR
        folder.mkdir(parents=True, exist_ok=True)
        stamp = record.created.astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        path = folder / f"cal_{stamp}.json"
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(record.to_dict(), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        with self.session() as s:
            row = self._insert_calibration(s, record)
            self._event(s, "calibration", details={"file": path.name, **record.summary(),
                                                   "id": row.id})  # fmt: skip
            return CalibrationRecord.from_dict(record.to_dict(), db_id=row.id)

    @staticmethod
    def _insert_calibration(s: Session, record: CalibrationRecord) -> Calibration:
        row = Calibration(
            device_id=record.device_id,
            created=record.created,
            um_per_px=record.um_per_px,
            fiducials=[list(p) for p in record.fiducials_px],
            focus_reference=record.focus_reference,
            focus_version=record.focus_version,
            flat_fields={k: dict(v) for k, v in record.flat_fields.items()},
        )
        s.add(row)
        s.flush()
        return row

    def calibrations(self, device_id: str | None = None) -> list[CalibrationRecord]:
        """Calibration history, newest first."""
        with self.session() as s:
            q = select(Calibration).order_by(Calibration.created.desc(), Calibration.id.desc())
            if device_id is not None:
                q = q.where(Calibration.device_id == device_id)
            return [self._record(c) for c in s.scalars(q)]

    def latest_calibration(self, device_id: str | None = None) -> CalibrationRecord | None:
        history = self.calibrations(device_id)
        return history[0] if history else None

    @staticmethod
    def _record(c: Calibration) -> CalibrationRecord:
        return CalibrationRecord(
            device_id=c.device_id,
            um_per_px=c.um_per_px,
            fiducials_px=tuple((float(x), float(y)) for x, y in c.fiducials),
            focus_reference=c.focus_reference,
            focus_version=c.focus_version,
            flat_fields=c.flat_fields,
            created=c.created if c.created.tzinfo else c.created.replace(tzinfo=UTC),
            db_id=c.id,
        )

    # ------------------------------------------------------------ export
    def export_rows(self, experiment_db_id: int) -> list[ExportRow]:
        rows: list[ExportRow] = []
        with self.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            if exp is None:
                raise StoreError(f"no experiment {experiment_db_id}")
            from colcount.analysis.layouts import GridLayout, layout_from_dict
            from colcount.analysis.spiral import SpiralLayout

            grid = layout_from_dict(exp.layout_definition)
            spots = {sp.name: sp for sp in grid.spots()} if isinstance(grid, GridLayout) else {}
            sector_volume: dict[str, float] = {}
            if isinstance(grid, SpiralLayout):
                for name in grid.region_names():
                    r0, r1, _a0, _a1 = grid.region(name)
                    sector_volume[name] = grid.volume_ul(r0, r1)
            for spec in exp.plates:
                base: dict[str, Any] = {
                    "seq": spec.seq,
                    "drug": spec.drug,
                    "concentration": spec.concentration,
                    "concentration_code": spec.concentration_code,
                    "time_point_h": spec.time_point_h,
                    "dilution_exp": spec.dilution_exp,
                    "volume_ul": spec.volume_ul,
                    "replicate_id": spec.replicate_id,
                    "status": spec.status,
                    "skip_reason": spec.skip_reason,
                    "comment": spec.comment,
                }
                primaries = sorted(
                    (i for i in spec.images if i.primary), key=lambda i: (iso(i.captured_at), i.id)
                )
                if not primaries:
                    rows.append(ExportRow(region=spec.region or "plate", **base))
                    continue
                img = primaries[-1]
                latest: dict[str, Count] = {}
                for c in img.counts:
                    latest[c.region] = c  # ordered by id: last wins
                if not latest:
                    rows.append(
                        ExportRow(
                            region=spec.region or "plate", image_file=Path(img.path).name, **base
                        )
                    )
                    continue
                for region, c in latest.items():
                    if region == "spots":
                        continue  # whole-plate count of a spot plate: the spots are the rows
                    spot = spots.get(region)
                    region_volume = sector_volume.get(region)
                    row_base = dict(base)
                    sample = ""
                    if spot is not None:
                        if spot.dilution_exp is not None:
                            row_base["dilution_exp"] = spot.dilution_exp
                        sample = spot.sample
                    corr = c.corrections[-1] if c.corrections else None
                    corrected = None
                    if corr is not None:
                        corrected = (
                            corr.override_count
                            if corr.override_count is not None
                            else corr.corrected_count
                        )
                    rows.append(
                        ExportRow(
                            region=region,
                            sample=sample,
                            volume_ul_region=region_volume,
                            auto_count=c.auto_count,
                            corrected_count=corrected,
                            flags=tuple(c.flags),
                            image_file=Path(img.path).name,
                            reviewed_by=corr.user if corr else "",
                            **row_base,
                        )
                    )
        return rows

    def export_header(
        self, experiment_db_id: int, exported_at: datetime | None = None
    ) -> ExportHeader:
        with self.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            if exp is None:
                raise StoreError(f"no experiment {experiment_db_id}")
            meta = self._experiment_meta(exp)
            meta["created"] = iso(exp.created)
            meta["status"] = exp.status
            return ExportHeader(
                experiment=meta,
                software_version=get_version(),
                exported_at=exported_at or now_utc(),
                profile=self._profile_dict(s, exp),
            )

    def export_csv(
        self, experiment_db_id: int, path: Path | None = None, exported_at: datetime | None = None
    ) -> Path:
        header = self.export_header(experiment_db_id, exported_at)
        text = format_export(header, self.export_rows(experiment_db_id))
        if path is None:
            with self.session() as s:
                exp = s.get(Experiment, experiment_db_id)
                assert exp is not None
                stamp = header.exported_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
                path = self.experiment_dir(exp) / (
                    f"{naming.sanitize_token(exp.project.project_id)}_"
                    f"{naming.sanitize_token(exp.experiment_id)}_export_{stamp}.csv"
                )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        with self.session() as s:
            exp = s.get(Experiment, experiment_db_id)
            self._event(s, "export", exp, details={"file": path.name})
        return path

    # ----------------------------------------------------------- reindex
    @classmethod
    def reindex(cls, data_root: Path) -> DataStore:
        """Rebuild the database from the files in ``data_root`` (``colcount reindex``).

        The old database is kept as ``colcount.sqlite.bak``.
        """
        db_path = data_root / DB_FILENAME
        if db_path.exists():
            backup = db_path.with_name(DB_FILENAME + ".bak")
            for suffix in ("", "-wal", "-shm"):
                src = Path(str(db_path) + suffix)
                if src.exists():
                    shutil.move(src, Path(str(backup) + suffix))
        store = cls(data_root)
        store._log_to_file = False
        try:
            store._rebuild()
        finally:
            store._log_to_file = True
        return store

    def _rebuild(self) -> None:
        exp_files = sorted(self.root.glob(f"*/*/*/{EXPERIMENT_FILE}"))
        keys: dict[tuple[str, str], int] = {}
        with self.session() as s:
            for path in exp_files:
                doc = json.loads(path.read_text("utf-8"))
                if doc.get("schema") != EXPERIMENT_SCHEMA:
                    log.warning("skipping %s: not an experiment file", path)
                    continue
                meta = ExperimentMeta(**{k: doc[k] for k in ExperimentMeta.__dataclass_fields__})
                exp = self._insert_experiment(
                    s, meta, doc["plates"], doc.get("imaging_profile"),
                    parse_iso(doc["created"]), doc.get("status", "setup"),
                )  # fmt: skip
                exp.folder = path.parent.relative_to(self.root).as_posix()
                exp.layout_definition = doc.get("layout_definition")
                keys[(meta.project_id, meta.experiment_id)] = exp.id
                self._load_images(s, exp, path.parent)
            for cal_path in sorted((self.root / CALIBRATION_DIR).glob("cal_*.json")):
                try:
                    record = CalibrationRecord.from_dict(json.loads(cal_path.read_text("utf-8")))
                except (ValueError, KeyError) as exc:
                    log.warning("reindex: skipping %s: %s", cal_path, exc)
                    continue
                self._insert_calibration(s, record)
            log.info("reindex: %d experiments", len(keys))
            self._replay_events(s, keys)

    def _load_images(self, s: Session, exp: Experiment, folder: Path) -> None:
        by_seq = {p.seq: p for p in exp.plates}
        sidecars = []
        for sc_path in folder.glob("*.json"):
            if sc_path.name == EXPERIMENT_FILE:
                continue
            try:
                sc = imageio.read_sidecar(sc_path)
            except (ValueError, OSError) as exc:
                log.warning("reindex: skipping %s: %s", sc_path, exc)
                continue
            sidecars.append((sc["capture"]["captured_at"], sc_path.name, sc_path, sc))
        for _, _, sc_path, sc in sorted(sidecars, key=lambda t: (t[0], t[1])):
            spec = by_seq.get(sc["plate"]["seq"])
            if spec is None:
                log.warning("reindex: %s refers to unknown plate %s", sc_path, sc["plate"]["seq"])
                continue
            image_file = sc_path.with_name(sc["image"]["file"])
            cap = sc["capture"]
            img = PlateImage(
                plate_spec=spec,
                mode=sc["image"]["mode"],
                primary=sc["image"].get("primary", True),
                path=image_file.relative_to(self.root).as_posix(),
                checksum=sc["image"]["pixel_sha256"],
                captured_at=parse_iso(cap["captured_at"]),
                exposure_us=cap["exposure_us"],
                gain_db=cap["gain_db"],
                light=cap.get("light", ""),
                drift_warnings=sc.get("drift_warnings", []),
            )
            s.add(img)
            counts: list[Count] = []
            for a in sc.get("analysis", []):
                c = Count(
                    plate_image=img,
                    region=a["region"],
                    algorithm_version=a["algorithm_version"],
                    params_hash=a["params_hash"],
                    auto_count=a["auto_count"],
                    flags=a["flags"],
                    runtime_s=a.get("runtime_s", 0.0),
                    created=parse_iso(a["created"]) if a.get("created") else now_utc(),
                )
                s.add(c)
                counts.append(c)
            for corr in sc.get("corrections", []):
                idx = corr.get("analysis_index", len(counts) - 1)
                if not 0 <= idx < len(counts):
                    log.warning("reindex: correction without analysis in %s", sc_path)
                    continue
                s.add(
                    Correction(
                        count=counts[idx],
                        user=corr["user"],
                        time=parse_iso(corr["time"]),
                        corrected_count=corr["corrected_count"],
                        override_count=corr.get("override_count"),
                        added_points=corr.get("added_points", []),
                        removed_points=corr.get("removed_points", []),
                        comment=corr.get("comment", ""),
                    )
                )
            s.flush()

    def _replay_events(self, s: Session, keys: Mapping[tuple[str, str], int]) -> None:
        path = self.root / EVENTS_FILE
        if not path.exists():
            return
        for lineno, line in enumerate(path.read_text("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                log.warning("reindex: %s line %d is not JSON", EVENTS_FILE, lineno)
                continue
            kind = rec.get("kind", "")
            user = rec.get("user", "")
            if kind == "user_added":
                existing = users.get_user(s, user)
                if existing is None:
                    users.add_user(s, user)
                else:
                    existing.active = True
            elif kind == "user_deactivated":
                existing = users.get_user(s, user)
                if existing is not None:
                    existing.active = False
            exp_id = keys.get((rec.get("project_id"), rec.get("experiment_id")))
            spec_id = None
            if exp_id is not None and rec.get("seq") is not None:
                spec_id = s.scalar(
                    select(PlateSpec.id).where(
                        PlateSpec.experiment_id == exp_id, PlateSpec.seq == rec["seq"]
                    )
                )
            s.add(
                Event(
                    time=parse_iso(rec["time"]),
                    kind=kind,
                    experiment_id=exp_id,
                    plate_spec_id=spec_id,
                    user=user,
                    details=rec.get("details", {}),
                )
            )

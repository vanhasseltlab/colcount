"""Calibration record (build plan 3.7): what a calibration found, as plain data."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np
from numpy.typing import NDArray

RECORD_VERSION = 1


@dataclass(frozen=True)
class CalibrationRecord:
    device_id: str
    um_per_px: float
    fiducials_px: tuple[tuple[float, float], ...]
    focus_reference: float | None = None
    #: Flat-field files per imaging mode, relative to the data root:
    #: ``{"BL": {"dark": ..., "gain": ...}}``.
    flat_fields: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    created: datetime = field(default_factory=lambda: datetime.now(UTC))
    notes: str = ""
    db_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "colcount.calibration",
            "schema_version": RECORD_VERSION,
            "device_id": self.device_id,
            "um_per_px": self.um_per_px,
            "fiducials_px": [list(p) for p in self.fiducials_px],
            "focus_reference": self.focus_reference,
            "flat_fields": {k: dict(v) for k, v in self.flat_fields.items()},
            "created": self.created.astimezone(UTC).isoformat(timespec="microseconds"),
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], db_id: int | None = None) -> CalibrationRecord:
        if data.get("schema") != "colcount.calibration":
            raise ValueError("not a calibration record")
        created = datetime.fromisoformat(data["created"])
        return cls(
            device_id=data["device_id"],
            um_per_px=float(data["um_per_px"]),
            fiducials_px=tuple((float(x), float(y)) for x, y in data["fiducials_px"]),
            focus_reference=data.get("focus_reference"),
            flat_fields=data.get("flat_fields", {}),
            created=created if created.tzinfo else created.replace(tzinfo=UTC),
            notes=data.get("notes", ""),
            db_id=db_id,
        )

    @property
    def fiducials(self) -> NDArray[np.float64]:
        return np.asarray(self.fiducials_px, dtype=float)

    def summary(self) -> dict[str, Any]:
        """Short form for sidecars and CSV headers."""
        return {
            "id": self.db_id,
            "created": self.to_dict()["created"],
            "device_id": self.device_id,
            "um_per_px": round(self.um_per_px, 4),
        }

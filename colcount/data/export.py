"""Per-experiment CSV export (build plan 2.7, architecture §3.5).

A header block of ``# key: value`` lines (experiment metadata, imaging
profile, calibration, software version, export time), then one row per plate
or region with all metadata, ``auto_count``, ``corrected_count``,
``final_count``, ``flags`` and the titre per ml. No aggregation: that is done
in R.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

EXPORT_FORMAT_VERSION = 1


def titre_per_ml(final_count: int | None, dilution_exp: int, volume_ul: float) -> float | None:
    """CFU (or PFU) per ml of the undiluted sample: count x 10^dilution x 1000 / volume (µl)."""
    if final_count is None:
        return None
    if volume_ul <= 0:
        raise ValueError("plating volume must be above 0")
    return final_count * 10.0**dilution_exp * 1000.0 / volume_ul


@dataclass(frozen=True)
class ExportRow:
    seq: int
    drug: str
    concentration: float
    concentration_code: int
    time_point_h: float
    dilution_exp: int
    volume_ul: float
    replicate_id: str
    region: str
    status: str
    sample: str = ""  # spot plates: the spot's sample, if the layout names one
    volume_ul_region: float | None = None  # spiral: volume deposited in this sector
    skip_reason: str = ""
    auto_count: int | None = None
    corrected_count: int | None = None
    flags: tuple[str, ...] = ()
    image_file: str = ""
    reviewed_by: str = ""
    comment: str = ""

    @property
    def final_count(self) -> int | None:
        return self.corrected_count if self.corrected_count is not None else self.auto_count


@dataclass(frozen=True)
class ExportHeader:
    experiment: Mapping[str, Any]  # project_id, experiment_id, operator, species, ...
    software_version: str
    exported_at: datetime
    profile: Mapping[str, Any] | None = None
    calibration: Mapping[str, Any] | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)


METADATA_COLUMNS = (
    "project_id", "experiment_id", "operator", "species", "strain", "count_type", "medium",
)  # fmt: skip


def _num(v: float | None) -> str:
    if v is None:
        return ""
    if float(v).is_integer() and abs(v) < 1e15:
        return str(int(v))
    return f"{v:.6g}"


def _header_value(v: Any) -> str:
    if isinstance(v, Mapping):
        return "; ".join(f"{k}={_header_value(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return ", ".join(_header_value(x) for x in v)
    if isinstance(v, float):
        return _num(v)
    return " ".join(str(v).split())  # keep the header on one line


def format_export(header: ExportHeader, rows: Iterable[ExportRow]) -> str:
    exp = header.experiment
    count_type = str(exp.get("count_type", "CFU")).upper()
    titre_col = f"{count_type.lower()}_per_ml"
    unit = str(exp.get("concentration_unit", ""))

    buf = io.StringIO()
    lines = [
        ("format", f"colcount export v{EXPORT_FORMAT_VERSION}"),
        ("software_version", header.software_version),
        ("exported_at", header.exported_at.isoformat(timespec="seconds")),
        *((k, exp[k]) for k in exp),
        ("imaging_profile", header.profile or "none"),
        ("calibration", header.calibration or "none"),
        ("titre_formula", f"{titre_col} = final_count * 10^dilution_exp * 1000 / volume_ul"),
        (
            "titre_formula_spiral",
            f"{titre_col} = final_count * 10^dilution_exp * 1000 / region_volume_ul",
        ),
        *header.extra.items(),
    ]
    for k, v in lines:
        buf.write(f"# {k}: {_header_value(v)}\n")

    w = csv.writer(buf, lineterminator="\n")
    w.writerow(
        [*METADATA_COLUMNS, "seq", "drug", "concentration", "concentration_unit",
         "concentration_code", "time_point_h", "dilution_exp", "volume_ul", "replicate_id",
         "region", "sample", "region_volume_ul", "status", "skip_reason", "auto_count",
         "corrected_count", "final_count", "flags", titre_col, "image_file", "reviewed_by",
         "comment"]
    )  # fmt: skip
    meta = [str(exp.get(c, "")) for c in METADATA_COLUMNS]
    for r in rows:
        if r.volume_ul_region is not None:  # spiral: the sector's own deposited volume
            titre = titre_per_ml(r.final_count, r.dilution_exp, r.volume_ul_region)
        else:
            titre = titre_per_ml(r.final_count, r.dilution_exp, r.volume_ul)
        w.writerow(
            [*meta, r.seq, r.drug, _num(r.concentration), unit, f"C{r.concentration_code}",
             _num(r.time_point_h), r.dilution_exp, _num(r.volume_ul), r.replicate_id, r.region,
             r.sample, _num(r.volume_ul_region), r.status, r.skip_reason, _num(r.auto_count),
             _num(r.corrected_count), _num(r.final_count), ";".join(r.flags), _num(titre),
             r.image_file, r.reviewed_by, r.comment]
        )  # fmt: skip
    return buf.getvalue()

"""Validation mode (build plan 9.2): two manual counts per plate against the app.

A technician counts a set of plates twice by hand (two people, or the same
person twice). Their sheet is imported, matched to the plates by file name or
by sequence number, and written out as a tidy CSV for R: one row per plate per
counter, plus the app's count, with the differences already computed.
"""

from __future__ import annotations

import csv
import io
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from colcount.data.export import ExportRow
from colcount.data.store import DataStore, iso, now_utc

#: Accepted column names in the manual sheet, lower case.
FILE_KEYS = ("image_file", "file", "filename", "image")
SEQ_KEYS = ("seq", "plate", "plate_seq")
COUNT_KEYS = ("count_1", "count1", "manual_1", "counter_1")
COUNT2_KEYS = ("count_2", "count2", "manual_2", "counter_2")
NAME_KEYS = ("counter_1_name", "counter1", "name_1")
NAME2_KEYS = ("counter_2_name", "counter2", "name_2")


class ValidationError(ValueError):
    pass


@dataclass(frozen=True)
class ManualRow:
    seq: int | None
    image_file: str
    count_1: int
    count_2: int | None = None
    counter_1: str = "counter_1"
    counter_2: str = "counter_2"


@dataclass(frozen=True)
class MatchedRow:
    seq: int
    image_file: str
    region: str
    auto_count: int
    corrected_count: int | None
    final_count: int
    counter: str
    manual_count: int
    flags: tuple[str, ...] = ()

    @property
    def difference(self) -> int:
        return self.final_count - self.manual_count

    @property
    def relative_difference(self) -> float | None:
        if self.manual_count == 0:
            return None
        return self.difference / self.manual_count


def _pick(row: Mapping[str, str], keys: Sequence[str]) -> str | None:
    for k in keys:
        v = row.get(k)
        if v not in (None, ""):
            return v
    return None


def parse_manual_counts(text: str) -> list[ManualRow]:
    """Read a manual-count sheet: one row per plate, one or two counts."""
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ValidationError("the sheet is empty")
    out: list[ManualRow] = []
    for n, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not any(row.values()):
            continue
        file_name = _pick(row, FILE_KEYS) or ""
        seq_text = _pick(row, SEQ_KEYS)
        count_text = _pick(row, COUNT_KEYS)
        if count_text is None:
            raise ValidationError(f"line {n}: no manual count (expected one of {COUNT_KEYS})")
        if not file_name and seq_text is None:
            raise ValidationError(f"line {n}: needs an image file name or a plate number")
        try:
            seq = int(float(seq_text)) if seq_text else None
            count_1 = int(float(count_text))
            second = _pick(row, COUNT2_KEYS)
            count_2 = int(float(second)) if second is not None else None
        except ValueError as exc:
            raise ValidationError(f"line {n}: counts must be whole numbers ({exc})") from None
        if count_1 < 0 or (count_2 is not None and count_2 < 0):
            raise ValidationError(f"line {n}: counts cannot be negative")
        out.append(
            ManualRow(seq, file_name, count_1, count_2,
                      _pick(row, NAME_KEYS) or "counter_1",
                      _pick(row, NAME2_KEYS) or "counter_2")
        )  # fmt: skip
    if not out:
        raise ValidationError("the sheet has no rows")
    return out


def combine_regions(rows: Sequence[ExportRow]) -> ExportRow:
    """Add a plate's regions up, so a whole-plate manual count has something to meet.

    A spot or spiral plate exports one row per region; the person counting it by
    eye writes down one number for the dish. The combined row carries the sums
    and every flag seen on the plate.
    """
    if len(rows) == 1:
        return rows[0]
    missing = [r.region for r in rows if r.final_count is None]
    if missing:
        raise ValidationError(f"plate {rows[0].seq}: no count for region(s) {', '.join(missing)}")
    auto = sum(r.auto_count or 0 for r in rows)
    corrected = (
        sum(r.final_count or 0 for r in rows)
        if any(r.corrected_count is not None for r in rows)
        else None
    )
    flags = tuple(dict.fromkeys(f for r in rows for f in r.flags))
    return replace(
        rows[0],
        region=f"all {len(rows)} regions",
        auto_count=auto,
        corrected_count=corrected,
        flags=flags,
        volume_ul_region=None,
        sample="",
    )


def match(store: DataStore, experiment_db_id: int, manual: Iterable[ManualRow]) -> list[MatchedRow]:
    """Match manual rows to the experiment's plates; raises on a row that matches none.

    A plate with regions (spots, spiral sectors) is matched as the sum of its
    regions, because the manual sheet holds one count per plate.
    """
    export = store.export_rows(experiment_db_id)
    by_file: dict[str, list[ExportRow]] = {}
    by_seq: dict[int, list[ExportRow]] = {}
    for r in export:
        if r.image_file:
            by_file.setdefault(r.image_file, []).append(r)
        by_seq.setdefault(r.seq, []).append(r)
    out: list[MatchedRow] = []
    for m in manual:
        found = by_file.get(m.image_file) or (by_seq.get(m.seq) if m.seq is not None else None)
        if not found:
            raise ValidationError(f"no plate for {m.image_file or f'seq {m.seq}'}")
        row = combine_regions(found)
        if row.final_count is None:
            raise ValidationError(f"plate {row.seq} has no count yet")
        for counter, count in ((m.counter_1, m.count_1), (m.counter_2, m.count_2)):
            if count is None:
                continue
            out.append(
                MatchedRow(row.seq, row.image_file, row.region, row.auto_count or 0,
                           row.corrected_count, row.final_count, counter, count, row.flags)
            )  # fmt: skip
    return out


@dataclass(frozen=True)
class Agreement:
    n_plates: int
    n_counts: int
    mean_relative_difference: float | None  # app vs manual, over plates with a manual count > 0
    max_relative_difference: float | None
    within_5_percent: float | None  # fraction of comparisons
    between_counters: float | None  # mean relative difference between the two manual counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_plates": self.n_plates,
            "n_counts": self.n_counts,
            "mean_relative_difference": self.mean_relative_difference,
            "max_relative_difference": self.max_relative_difference,
            "within_5_percent": self.within_5_percent,
            "between_counters": self.between_counters,
        }


def agreement(rows: Sequence[MatchedRow]) -> Agreement:
    rels = [abs(r.relative_difference) for r in rows if r.relative_difference is not None]
    by_plate: dict[tuple[int, str], list[MatchedRow]] = {}
    for r in rows:
        by_plate.setdefault((r.seq, r.region), []).append(r)
    pairs = [
        abs(a.manual_count - b.manual_count) / max(a.manual_count, 1)
        for group in by_plate.values()
        if len(group) >= 2
        for a, b in [group[:2]]
    ]
    return Agreement(
        n_plates=len(by_plate),
        n_counts=len(rows),
        mean_relative_difference=statistics.fmean(rels) if rels else None,
        max_relative_difference=max(rels) if rels else None,
        within_5_percent=(sum(1 for r in rels if r <= 0.05) / len(rels)) if rels else None,
        between_counters=statistics.fmean(pairs) if pairs else None,
    )


def format_validation_csv(
    rows: Sequence[MatchedRow],
    header: Mapping[str, Any] | None = None,
    exported_at: datetime | None = None,
) -> str:
    """Tidy CSV for R: one row per plate per counter."""
    buf = io.StringIO()
    buf.write("# format: colcount validation v1\n")
    buf.write(f"# exported_at: {iso(exported_at or now_utc())}\n")
    for k, v in (header or {}).items():
        buf.write(f"# {k}: {v}\n")
    for k, v in agreement(rows).to_dict().items():
        buf.write(f"# {k}: {'' if v is None else v}\n")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([
        "seq", "image_file", "region", "counter", "manual_count", "auto_count",
        "corrected_count", "final_count", "difference", "relative_difference", "flags",
    ])  # fmt: skip
    for r in rows:
        rel = r.relative_difference
        w.writerow([
            r.seq, r.image_file, r.region, r.counter, r.manual_count, r.auto_count,
            "" if r.corrected_count is None else r.corrected_count, r.final_count,
            r.difference, "" if rel is None else f"{rel:.4f}", ";".join(r.flags),
        ])  # fmt: skip
    return buf.getvalue()


def export_validation(
    store: DataStore,
    experiment_db_id: int,
    sheet: Path,
    out_path: Path | None = None,
    exported_at: datetime | None = None,
) -> tuple[Path, Agreement]:
    rows = match(store, experiment_db_id, parse_manual_counts(sheet.read_text("utf-8-sig")))
    head = store.export_header(experiment_db_id, exported_at)
    meta = {k: head.experiment.get(k, "") for k in ("project_id", "experiment_id", "operator")}
    meta["software_version"] = head.software_version
    meta["manual_sheet"] = sheet.name
    text = format_validation_csv(rows, meta, exported_at or head.exported_at)
    if out_path is None:
        out_path = sheet.with_name(f"{sheet.stem}_validation.csv")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8", newline="")
    stats = agreement(rows)
    store.log_event("export_validation", experiment_db_id,
                    details={"file": out_path.name, **stats.to_dict()})  # fmt: skip
    return out_path, stats


TEMPLATE = """image_file,seq,counter_1_name,count_1,counter_2_name,count_2
,1,Ana,,Bram,
,2,Ana,,Bram,
"""

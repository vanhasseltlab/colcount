"""View-model of the Experiment setup screen (build plan 5.5).

Holds the metadata form, the plate table and the run options, with the
edits the screen offers: build from conditions, import a CSV, edit a cell,
fill down, insert/delete rows. No Qt; the screen only binds widgets to it.

Carry-forward: a new experiment starts from the operator's last one (same
project, species, strain, medium, ...), with the experiment ID counted up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from sqlalchemy import select

from colcount.acquisition.profile import DEFAULT_PROFILES, ImagingProfile
from colcount.analysis.layouts import GridLayout, layout_from_dict
from colcount.analysis.spiral import SpiralLayout
from colcount.data.csv_import import read_plate_table
from colcount.data.models import Experiment
from colcount.data.plate_table import (
    DEFAULT_VOLUME_UL,
    ConditionSet,
    DrugSpec,
    PlateRow,
    build_plate_table,
    number_rows,
)
from colcount.data.store import DataStore, ExperimentMeta

#: Plate table columns the editor shows, in order, with their types.
TABLE_COLUMNS: tuple[tuple[str, type], ...] = (
    ("drug", str),
    ("concentration", float),
    ("time_point_h", float),
    ("dilution_exp", int),
    ("replicate_id", str),
    ("volume_ul", float),
    ("comment", str),
)
REVIEW_MODES = ("flagged", "sample", "every_plate", "none")
CARRIED_META = ("project_id", "species", "strain", "count_type", "medium", "concentration_unit")


def next_experiment_id(previous: str) -> str:
    """``EXP02`` -> ``EXP03``, ``run9`` -> ``run10``; no trailing number -> append ``2``."""
    m = re.search(r"(\d+)$", previous)
    if not m:
        return previous + "2" if previous else "EXP01"
    n = m.group(1)
    return previous[: m.start()] + str(int(n) + 1).zfill(len(n))


def parse_list(text: str, kind: type = float) -> list[Any]:
    """``"0, 0.5 1;2"`` -> ``[0.0, 0.5, 1.0, 2.0]``; raises ValueError naming the bad item."""
    out = []
    for item in re.split(r"[,;\s]+", text.strip()):
        if not item:
            continue
        try:
            out.append(kind(item))
        except ValueError:
            raise ValueError(f"not a number: {item!r}") from None
    return out


@dataclass
class SetupModel:
    meta: dict[str, Any] = field(
        default_factory=lambda: {f.name: f.default for f in fields(ExperimentMeta)}
    )
    rows: list[PlateRow] = field(default_factory=list)
    profile: ImagingProfile = DEFAULT_PROFILES["clear agar"]
    review_mode: str = "flagged"
    layout: GridLayout | SpiralLayout | None = None  # None: spread plate

    # -------------------------------------------------------------- build
    @classmethod
    def from_last(cls, store: DataStore, operator: str) -> SetupModel:
        """Defaults carried forward from the operator's most recent experiment."""
        m = cls()
        m.meta["operator"] = operator
        m.meta["project_id"] = ""
        m.meta["experiment_id"] = "EXP01"
        with store.session() as s:
            last = s.scalars(
                select(Experiment)
                .where(Experiment.operator == operator)
                .order_by(Experiment.created.desc(), Experiment.id.desc())
                .limit(1)
            ).first()
            if last is not None:
                m.meta.update(
                    project_id=last.project.project_id,
                    species=last.species,
                    strain=last.strain,
                    count_type=last.count_type,
                    medium=last.medium,
                    concentration_unit=last.concentration_unit,
                    layout=last.layout,
                )
                m.review_mode = last.review_mode
                m.layout = layout_from_dict(last.layout_definition)
                m.meta["experiment_id"] = next_experiment_id(last.experiment_id)
                taken = {
                    e.experiment_id
                    for e in s.scalars(select(Experiment).where(Experiment.project == last.project))
                }
                while m.meta["experiment_id"] in taken:
                    m.meta["experiment_id"] = next_experiment_id(m.meta["experiment_id"])
        if m.meta["count_type"] == "PFU":
            m.profile = DEFAULT_PROFILES["PFU"]
        return m

    def build(
        self,
        drugs: dict[str, str],
        time_points: str,
        dilutions: str,
        replicates: int = 1,
        volume_ul: float = DEFAULT_VOLUME_UL,
    ) -> None:
        """Condition builder: ``{"COL": "0 0.5 1", "control": "0"}`` and lists as text."""
        specs = [DrugSpec(name.strip(), parse_list(concs)) for name, concs in drugs.items()]
        cond = ConditionSet(
            specs,
            parse_list(time_points),
            parse_list(dilutions, int),
            [str(i) for i in range(1, replicates + 1)],
            volume_ul,
        )
        self.rows = build_plate_table(cond)

    def import_csv(self, path: Path) -> None:
        self.rows = read_plate_table(path)

    # --------------------------------------------------------------- edit
    def _renumber(self) -> None:
        self.rows = number_rows(self.rows)

    def set_cell(self, row: int, column: str, value: Any) -> None:
        kind = dict(TABLE_COLUMNS)[column]
        if isinstance(value, str) and kind is not str:
            value = value.strip()
            if not value:
                raise ValueError(f"{column} cannot be empty")
        try:
            v = kind(value)
        except ValueError:
            raise ValueError(f"{column}: not a number: {value!r}") from None
        if column == "dilution_exp" and isinstance(v, int) and v < 0:
            raise ValueError("dilution is a positive exponent (10^-n)")
        self.rows[row] = replace(self.rows[row], **{column: v})
        self._renumber()

    def fill_down(self, column: str, start: int, end: int) -> None:
        """Copy the value of row ``start`` into rows ``start+1 .. end`` (inclusive)."""
        value = getattr(self.rows[start], column)
        for i in range(start + 1, end + 1):
            self.rows[i] = replace(self.rows[i], **{column: value})
        self._renumber()

    def insert_row(self, at: int) -> None:
        """Insert a copy of the row above (or a blank control row at the top)."""
        src = self.rows[at - 1] if 0 < at <= len(self.rows) else None
        new = replace(src, comment="") if src else PlateRow("control", 0.0, 0.0, 0)
        self.rows.insert(at, new)
        self._renumber()

    def delete_rows(self, indices: list[int]) -> None:
        for i in sorted(set(indices), reverse=True):
            del self.rows[i]
        self._renumber()

    # ----------------------------------------------------------- validate
    def errors(self) -> list[str]:
        errs = []
        for name in ("project_id", "experiment_id", "operator"):
            if not str(self.meta.get(name, "")).strip():
                errs.append(f"{name.replace('_', ' ')} is required")
        if not self.rows:
            errs.append("the plate table is empty")
        for r in self.rows:
            if not r.drug.strip():
                errs.append(f"plate {r.seq}: drug is empty")
            if r.volume_ul <= 0:
                errs.append(f"plate {r.seq}: volume must be positive")
        if self.review_mode not in REVIEW_MODES:
            errs.append(f"unknown review mode {self.review_mode!r}")
        return errs

    def create(self, store: DataStore) -> int:
        errs = self.errors()
        if errs:
            raise ValueError("; ".join(errs))
        names = {f.name for f in fields(ExperimentMeta)}
        meta = ExperimentMeta(
            **{
                **{k: v for k, v in self.meta.items() if k in names},
                "review_mode": self.review_mode,
            }
        )
        meta = replace(meta, layout="grid" if self.layout is not None else "spread")
        layout = self.layout.to_dict() if self.layout is not None else None
        return store.create_experiment(meta, self.rows, self.profile.to_dict(), layout=layout)

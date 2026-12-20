"""Plate table generation (build plan 2.5).

A time-kill experiment is a product of conditions: drugs (each with its
concentrations), time points, replicates and dilutions. The table lists one
row per plate in imaging order:

    time point -> drug (as entered) -> concentration (ascending) -> replicate -> dilution

which is the order plates come off the bench at each sampling time. Rows are
numbered from 1 (``seq``) and each drug's concentrations get codes C0 (zero,
control), C1, C2... ascending (:func:`colcount.data.naming.concentration_codes`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from typing import Any

from colcount.data.naming import concentration_codes

DEFAULT_VOLUME_UL = 100.0


@dataclass(frozen=True)
class PlateRow:
    drug: str
    concentration: float
    time_point_h: float
    dilution_exp: int
    replicate_id: str = "1"
    volume_ul: float = DEFAULT_VOLUME_UL
    comment: str = ""
    region: str | None = None
    seq: int = 0
    concentration_code: int = 0


@dataclass(frozen=True)
class DrugSpec:
    name: str
    concentrations: Sequence[float]


@dataclass(frozen=True)
class ConditionSet:
    drugs: Sequence[DrugSpec]
    time_points_h: Sequence[float]
    dilutions: Sequence[int]
    replicates: Sequence[str] = ("1",)
    volume_ul: float = DEFAULT_VOLUME_UL
    #: Optional per-time-point dilutions, overriding ``dilutions`` (late time points
    #: of a killing drug often need lower dilutions).
    dilutions_by_time: Mapping[float, Sequence[int]] = field(default_factory=dict)


def build_plate_table(conditions: ConditionSet) -> list[PlateRow]:
    """Expand conditions into numbered rows with concentration codes."""
    if not conditions.drugs:
        raise ValueError("at least one drug (or control) is needed")
    for name, seq in (
        ("time points", conditions.time_points_h),
        ("dilutions", conditions.dilutions),
        ("replicates", conditions.replicates),
    ):
        if not seq:
            raise ValueError(f"at least one value is needed for {name}")
    names = [d.name for d in conditions.drugs]
    if len(set(names)) != len(names):
        raise ValueError("drug names must be unique")
    rows: list[PlateRow] = []
    for t in conditions.time_points_h:
        dils = conditions.dilutions_by_time.get(t, conditions.dilutions)
        for drug in conditions.drugs:
            for conc in sorted(set(drug.concentrations)):
                for rep in conditions.replicates:
                    for d in sorted(set(dils)):
                        rows.append(
                            PlateRow(
                                drug=drug.name,
                                concentration=float(conc),
                                time_point_h=float(t),
                                dilution_exp=int(d),
                                replicate_id=str(rep),
                                volume_ul=conditions.volume_ul,
                            )
                        )
    return number_rows(rows)


def number_rows(rows: Iterable[PlateRow]) -> list[PlateRow]:
    """Assign ``seq`` (1..N, in the given order) and concentration codes per drug."""
    rows = list(rows)
    by_drug: dict[str, list[float]] = {}
    for r in rows:
        by_drug.setdefault(r.drug, []).append(r.concentration)
    codes = {drug: concentration_codes(concs) for drug, concs in by_drug.items()}
    return [
        replace(r, seq=i, concentration_code=codes[r.drug][r.concentration])
        for i, r in enumerate(rows, start=1)
    ]


CARRY_FORWARD_FIELDS = ("drug", "concentration", "time_point_h", "volume_ul", "replicate_id")


def carry_forward(
    rows: Sequence[Mapping[str, Any]], keys: Sequence[str] = CARRY_FORWARD_FIELDS
) -> list[dict[str, Any]]:
    """Fill blank cells (None or empty string) from the row above, for ``keys`` only."""
    out: list[dict[str, Any]] = []
    previous: dict[str, Any] = {}
    for row in rows:
        filled = dict(row)
        for k in keys:
            if filled.get(k) in (None, "") and k in previous:
                filled[k] = previous[k]
        out.append(filled)
        previous = {k: v for k, v in filled.items() if v not in (None, "")}
    return out


def row_to_dict(row: PlateRow) -> dict[str, Any]:
    return {f.name: getattr(row, f.name) for f in fields(PlateRow)}


def row_from_dict(data: Mapping[str, Any]) -> PlateRow:
    names = {f.name for f in fields(PlateRow)}
    return PlateRow(**{k: v for k, v in data.items() if k in names})

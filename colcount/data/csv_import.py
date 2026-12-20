"""Plate-table CSV import (build plan 2.6).

Columns (header row required, any order, case-insensitive):

==============  ======================================  ========
column          meaning                                 required
==============  ======================================  ========
drug            drug name, or e.g. CTRL                 yes
concentration   number (unit set per experiment)        yes
time_point_h    sampling time, hours                    yes
dilution        exponent n of 10^-n                     yes
replicate       replicate id                            no (1)
volume_ul       plated volume, µl                       no (100)
comment         free text                               no
region          grid spot or spiral sector              no
==============  ======================================  ========

A blank cell repeats the value of the row above (carry-forward), except for
``dilution``, ``comment`` and ``region``. Comma, semicolon and tab separated
files are accepted; in semicolon files a decimal comma is accepted too (Dutch
Excel). Every problem is reported with its line number.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from importlib import resources
from pathlib import Path
from typing import Any

from colcount.data.plate_table import DEFAULT_VOLUME_UL, PlateRow, carry_forward, number_rows

COLUMNS = (
    "drug",
    "concentration",
    "time_point_h",
    "dilution",
    "replicate",
    "volume_ul",
    "comment",
    "region",
)
REQUIRED = ("drug", "concentration", "time_point_h", "dilution")
CARRY = ("drug", "concentration", "time_point_h", "replicate", "volume_ul")
ALIASES = {"dilution_exp": "dilution", "replicate_id": "replicate", "time_h": "time_point_h"}


class PlateTableImportError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("\n".join(errors))
        self.errors = errors


def template_text() -> str:
    return (
        resources.files("colcount.data")
        .joinpath("templates/plate_table_template.csv")
        .read_text("utf-8")
    )


def _number(text: str, decimal_comma: bool) -> float:
    t = text.strip()
    if decimal_comma:
        t = t.replace(",", ".")
    value = float(t)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError
    return value


class _NumberReader:
    """Reads numeric cells of one row, collecting errors with the line number."""

    def __init__(
        self, row: dict[str, Any], lineno: int, errors: list[str], decimal_comma: bool
    ) -> None:
        self.row, self.lineno, self.errors, self.decimal_comma = row, lineno, errors, decimal_comma

    def __call__(
        self, key: str, default: float | None = None, *, integer: bool = False, minimum: float = 0.0
    ) -> float:
        value = self.row.get(key, "")
        where = f"line {self.lineno}: '{key}'"
        if value in ("", None):
            if default is not None:
                return default
            self.errors.append(f"{where} is empty and there is no row above to copy")
            return 0.0
        try:
            v = _number(str(value), self.decimal_comma)
        except ValueError:
            self.errors.append(f"{where} = {value!r} is not a number")
            return 0.0
        if integer and not v.is_integer():
            self.errors.append(f"{where} = {value!r} must be a whole number")
        if v < minimum:
            self.errors.append(f"{where} = {value!r} must be at least {minimum:g}")
        return v


def parse_plate_table(text: str) -> list[PlateRow]:
    text = text.lstrip("\ufeff")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = list(reader)
    errors: list[str] = []
    if not rows:
        raise PlateTableImportError(["line 1: the file is empty"])
    header = [ALIASES.get(h.strip().lower(), h.strip().lower()) for h in rows[0]]
    unknown = [h for h in header if h and h not in COLUMNS]
    if unknown:
        errors.append(
            f"line 1: unknown column(s) {', '.join(unknown)}; expected {', '.join(COLUMNS)}"
        )
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        errors.append(f"line 1: missing column(s) {', '.join(missing)}")
    if errors:
        raise PlateTableImportError(errors)

    raw: list[dict[str, Any]] = []
    lines: list[int] = []
    for lineno, cells in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in cells):
            continue
        if len(cells) > len(header) and any(c.strip() for c in cells[len(header) :]):
            errors.append(f"line {lineno}: more cells than columns")
            continue
        raw.append(
            {h: (cells[i].strip() if i < len(cells) else "") for i, h in enumerate(header) if h}
        )
        lines.append(lineno)
    if not raw:
        raise PlateTableImportError(["the file has a header but no plate rows"])

    filled = carry_forward(raw, CARRY)
    decimal_comma = delimiter == ";"
    out: list[PlateRow] = []
    for lineno, row in zip(lines, filled, strict=True):
        row_errors: list[str] = []

        drug = str(row.get("drug", "")).strip()
        if not drug:
            row_errors.append(f"line {lineno}: 'drug' is empty and there is no row above to copy")
        num = _NumberReader(row, lineno, row_errors, decimal_comma)
        conc = num("concentration")
        t = num("time_point_h")
        dil = num("dilution", integer=True)
        if dil > 20:
            row_errors.append(f"line {lineno}: 'dilution' = {dil:g} is above 20")
        vol = num("volume_ul", DEFAULT_VOLUME_UL)
        if vol <= 0:
            row_errors.append(f"line {lineno}: 'volume_ul' must be above 0")
        if row_errors:
            errors.extend(row_errors)
            continue
        out.append(
            PlateRow(
                drug=drug,
                concentration=conc,
                time_point_h=t,
                dilution_exp=int(dil),
                replicate_id=str(row.get("replicate") or "1"),
                volume_ul=vol,
                comment=str(row.get("comment", "")),
                region=(str(row["region"]) if row.get("region") else None),
            )
        )
    if errors:
        raise PlateTableImportError(errors)
    return number_rows(out)


def read_plate_table(path: Path) -> list[PlateRow]:
    return parse_plate_table(path.read_text("utf-8-sig"))


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else repr(float(v))


def format_plate_table(rows: Iterable[PlateRow]) -> str:
    """CSV text in the import format (every cell written, no carry-forward)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    for r in rows:
        w.writerow(
            [r.drug, _fmt(r.concentration), _fmt(r.time_point_h), r.dilution_exp, r.replicate_id,
             _fmt(r.volume_ul), r.comment, r.region or ""]
        )  # fmt: skip
    return buf.getvalue()

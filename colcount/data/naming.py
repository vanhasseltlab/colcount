"""File and folder names (build plan 2.3, architecture §3.5).

Folder ``{data_root}/{operator}/{PROJ}/{EXP}/``, file
``{PROJ}_{EXP}_{DRUG}_C{n}_T{h}_D{n}_R{n}.tiff`` (``CH01_EXP02_COL_C1_T10_D4_R1.tiff``).
Every token is reduced to ``[A-Za-z0-9-]`` so the result is a valid Windows
path whatever the user typed, and the whole path is kept under the classic
260-character limit by shortening the longest tokens.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path

#: Windows MAX_PATH including the terminating NUL.
WINDOWS_MAX_PATH = 260
MAX_TOKEN = 40
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}  # fmt: skip


class PathTooLongError(ValueError):
    """Even with every token shortened, the path does not fit."""


def sanitize_token(text: str, fallback: str = "X", max_len: int = MAX_TOKEN) -> str:
    """Reduce free text to ``[A-Za-z0-9-]``: accents dropped, everything else becomes ``-``."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    token = re.sub(r"[^A-Za-z0-9-]+", "-", ascii_text)
    token = re.sub(r"-{2,}", "-", token).strip("-")[:max_len].strip("-")
    if not token:
        token = fallback
    if token.upper() in _RESERVED:
        token += "-"
    return token


def format_number(value: float) -> str:
    """Compact number for a file name: 10 -> ``10``, 0.5 -> ``0p5``, -1 -> ``m1``."""
    text = str(int(value)) if float(value).is_integer() else f"{value:.6g}"
    return text.replace("-", "m").replace(".", "p").replace("+", "")


def concentration_codes(concentrations: Iterable[float]) -> dict[float, int]:
    """Map each concentration of one drug to its code: 0 -> C0, then C1, C2... ascending."""
    values = sorted(set(concentrations))
    codes: dict[float, int] = {}
    n = 1
    for v in values:
        if v == 0:
            codes[v] = 0
        else:
            codes[v] = n
            n += 1
    return codes


def plate_stem(
    project: str,
    experiment: str,
    drug: str,
    concentration_code: int,
    time_point_h: float,
    dilution_exp: int,
    replicate: str,
) -> str:
    tokens = [
        sanitize_token(project),
        sanitize_token(experiment),
        sanitize_token(drug, fallback="NONE"),
        f"C{concentration_code}",
        f"T{format_number(time_point_h)}",
        f"D{dilution_exp}",
        f"R{sanitize_token(str(replicate), fallback='1')}",
    ]
    return "_".join(tokens)


def experiment_folder(operator: str, project: str, experiment: str) -> Path:
    """Folder relative to the data root."""
    return (
        Path(sanitize_token(operator, fallback="unknown"))
        / sanitize_token(project)
        / sanitize_token(experiment)
    )


def fit_path(data_root: Path, parts: Sequence[str], suffix: str, extra: int = 0) -> Path:
    """Join ``parts`` (folders and a stem) under ``data_root``, shortening tokens to fit.

    ``extra`` reserves characters for suffixes added later (``_2``, ``_dark``,
    ``.json`` sidecar). Tokens inside each part are separated by ``_``; the
    longest token is shortened first.
    """
    budget = WINDOWS_MAX_PATH - 1 - extra
    split = [p.split("_") for p in parts]

    def build() -> Path:
        return data_root.joinpath(*["_".join(t) for t in split[:-1]], "_".join(split[-1]) + suffix)

    path = build()
    while len(str(path)) > budget:
        longest = max((len(t), i, j) for i, toks in enumerate(split) for j, t in enumerate(toks))
        length, i, j = longest
        if length <= 4:
            raise PathTooLongError(f"data root too deep for a valid Windows path: {data_root}")
        split[i][j] = split[i][j][: length - 1].rstrip("-") or "X"
        path = build()
    return path


#: Room kept for a collision suffix, a mode suffix and the sidecar extension.
RESERVED_SUFFIX = len("_99") + len("_dark") + len(".json") - len(".tiff") + 1


def plate_image_paths(
    data_root: Path,
    operator: str,
    project: str,
    experiment: str,
    stem: str,
    mode_suffixes: Sequence[str] = ("",),
) -> list[Path]:
    """Windows-safe paths for the images of one capture (folders not created).

    ``mode_suffixes[0]`` is normally ``""`` (primary mode, ``..._R1.tiff``),
    others give ``..._R1_dark.tiff``. On a collision with any existing file,
    all get the same ``_2``, ``_3``... suffix so they stay a set.
    """
    folder = experiment_folder(operator, project, experiment)
    base = fit_path(data_root, [*folder.parts, stem], ".tiff", extra=RESERVED_SUFFIX)

    def names(tag: str) -> list[Path]:
        return [
            base.with_name(f"{base.stem}{tag}{'_' + s if s else ''}.tiff") for s in mode_suffixes
        ]

    paths = names("")
    n = 2
    while any(p.exists() or p.with_suffix(".json").exists() for p in paths):
        paths = names(f"_{n}")
        n += 1
    return paths

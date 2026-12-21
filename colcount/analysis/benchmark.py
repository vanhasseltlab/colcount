"""Benchmark harness (build plan 4.8).

Two sources of plates:

- synthetic: the generator with known counts (10 to 1000 colonies, three size
  classes, some touching), for regression checks without hardware;
- a folder of real images with manual counts: ``manual_counts.csv`` with
  columns ``file,manual_count`` (``file`` relative to the folder).

Reports count error and runtime per plate, and a summary table for
``docs/benchmarks.md``.
"""

from __future__ import annotations

import csv
import statistics
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import tifffile
from numpy.typing import NDArray

from colcount.analysis.params import ALGORITHM_VERSION, AnalysisParams
from colcount.analysis.pipeline import analyze
from colcount.devices.synth import PlateSpec, generate

SIZE_CLASSES_MM = {"small": 0.6, "medium": 1.0, "large": 2.0}
COUNTS = (10, 30, 100, 300, 1000)


@dataclass(frozen=True)
class Case:
    name: str
    image: NDArray[np.uint16]
    truth: int
    mode: str = "BL"


@dataclass(frozen=True)
class CaseResult:
    name: str
    truth: int
    count: int
    flags: tuple[str, ...]
    runtime_s: float

    @property
    def error(self) -> int:
        return self.count - self.truth

    @property
    def rel_error(self) -> float:
        return self.error / self.truth if self.truth else float(self.count > 0)


def synthetic_cases(
    counts: Iterable[int] = COUNTS,
    sizes: dict[str, float] | None = None,
    touching_fraction: float = 0.1,
    seed: int = 0,
    mode: str = "BL",
) -> Iterator[Case]:
    """Synthetic plates; combinations that do not fit on a plate are skipped."""
    sizes = sizes or SIZE_CLASSES_MM
    for i, (size_name, d) in enumerate(sizes.items()):
        for n in counts:
            spec = PlateSpec(
                n_colonies=n, colony_diameter_mm=d, touching_fraction=touching_fraction,
                seed=seed + 1000 * i + n, mode=mode,  # type: ignore[arg-type]
            )  # fmt: skip
            try:
                s = generate(spec)
            except ValueError:
                continue
            yield Case(f"{size_name}-{n}", s.image, n, mode)


def folder_cases(folder: Path) -> Iterator[Case]:
    with open(folder / "manual_counts.csv", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            yield Case(row["file"], tifffile.imread(folder / row["file"]), int(row["manual_count"]))


def run(cases: Iterable[Case], params: AnalysisParams | None = None) -> list[CaseResult]:
    out = []
    for case in cases:
        t0 = time.perf_counter()
        r = analyze(case.image, mode=case.mode, params=params)
        out.append(
            CaseResult(case.name, case.truth, r.count, tuple(r.flags), time.perf_counter() - t0)
        )
    return out


def summary_markdown(results: list[CaseResult], title: str = "Benchmark") -> str:
    lines = [
        f"### {title}",
        "",
        f"Algorithm `{ALGORITHM_VERSION}`, parameters `{AnalysisParams().hash()}`.",
        "",
        "| plate | true | counted | error | error % | flags | runtime (s) |",
        "|---|---:|---:|---:|---:|---|---:|",
    ]
    for r in results:
        lines.append(
            f"| {r.name} | {r.truth} | {r.count} | {r.error:+d} | {100 * r.rel_error:+.1f} | "
            f"{', '.join(r.flags)} | {r.runtime_s:.2f} |"
        )
    in_range = [r for r in results if 30 <= r.truth <= 300]
    if in_range:
        worst = max(abs(r.rel_error) for r in in_range)
        lines += ["", f"Worst error for 30 to 300 colonies: {100 * worst:.1f} %."]
    if results:
        lines.append(
            f"Median runtime: {statistics.median(r.runtime_s for r in results):.2f} s per plate."
        )
    return "\n".join(lines) + "\n"

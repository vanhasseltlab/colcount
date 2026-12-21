"""Region editor model (build plan 8.3): move and resize spot circles, no Qt.

Works in plate millimetres; the screen converts clicks with the plate centre
and scale that :func:`colcount.analysis.pipeline.fit_layout` returned.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from colcount.analysis.layouts import GRID_TEMPLATES, GridLayout, Spot
from colcount.analysis.spiral import SpiralLayout

LAYOUT_LIBRARY_FILE = "layouts.json"

#: Spiral templates offered by the setup screen; the deposition table of the
#: plater in use should replace the example one before real spiral runs.
SPIRAL_TEMPLATES: dict[str, SpiralLayout] = {
    "spiral, 4 rings x 4 sectors": SpiralLayout("spiral, 4 rings x 4 sectors"),
    "spiral, 4 rings, whole rings": SpiralLayout("spiral, 4 rings, whole rings", sectors=1),
}


@dataclass
class RegionEditor:
    layout: GridLayout
    center_px: tuple[float, float]
    um_per_px: float
    selected: str | None = None
    _undo: list[GridLayout] = field(default_factory=list)

    def to_mm(self, x_px: float, y_px: float) -> tuple[float, float]:
        k = self.um_per_px / 1000.0
        return (x_px - self.center_px[0]) * k, (y_px - self.center_px[1]) * k

    def circles_px(self) -> list[tuple[str, float, float, float]]:
        return [(s.name, *s.to_px(self.center_px, self.um_per_px)) for s in self.layout.spots()]

    def select_at(self, x_px: float, y_px: float) -> str | None:
        """Select the spot under a click (nearest centre within its radius)."""
        xm, ym = self.to_mm(x_px, y_px)
        best = None
        best_d = math.inf
        for s in self.layout.spots():
            d = math.hypot(s.x_mm - xm, s.y_mm - ym)
            if d <= s.diameter_mm / 2 and d < best_d:
                best, best_d = s.name, d
        self.selected = best
        return best

    def _spot(self) -> Spot:
        if self.selected is None:
            raise ValueError("no spot selected")
        return next(s for s in self.layout.spots() if s.name == self.selected)

    def _set(self, layout: GridLayout) -> None:
        self._undo.append(self.layout)
        self.layout = layout

    def move(self, dx_mm: float, dy_mm: float) -> None:
        """Move the selected spot, or the whole grid when none is selected."""
        if self.selected is None:
            self._set(self.layout.shifted(dx_mm, dy_mm))
            return
        s = self._spot()
        self._set(self.layout.with_spot(replace(s, x_mm=s.x_mm + dx_mm, y_mm=s.y_mm + dy_mm)))

    def place(self, x_px: float, y_px: float) -> None:
        """Put the selected spot's centre at a clicked point."""
        xm, ym = self.to_mm(x_px, y_px)
        s = self._spot()
        self._set(self.layout.with_spot(replace(s, x_mm=xm, y_mm=ym)))

    def resize(self, d_mm: float) -> None:
        s = self._spot()
        new = max(1.0, s.diameter_mm + d_mm)
        self._set(self.layout.with_spot(replace(s, diameter_mm=new)))

    def set_spot(self, dilution_exp: int | None = None, sample: str | None = None) -> None:
        s = self._spot()
        self._set(self.layout.with_spot(replace(
            s,
            dilution_exp=s.dilution_exp if dilution_exp is None else dilution_exp,
            sample=s.sample if sample is None else sample,
        )))  # fmt: skip

    def undo(self) -> bool:
        if not self._undo:
            return False
        self.layout = self._undo.pop()
        return True


class LayoutLibrary:
    """Grid templates: built-ins plus saved ones in ``layouts.json`` in the data root."""

    def __init__(self, data_root: Path) -> None:
        self.path = data_root / LAYOUT_LIBRARY_FILE

    def _saved(self) -> dict[str, GridLayout | SpiralLayout]:
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text("utf-8"))
        out: dict[str, GridLayout | SpiralLayout] = {}
        for d in data.get("layouts", []):
            out[d["name"]] = (
                SpiralLayout.from_dict(d) if d.get("kind") == "spiral" else GridLayout.from_dict(d)
            )
        return out

    def names(self) -> list[str]:
        built_in = {**GRID_TEMPLATES, **SPIRAL_TEMPLATES}
        return list(built_in) + sorted(n for n in self._saved() if n not in built_in)

    def get(self, name: str) -> GridLayout | SpiralLayout:
        if name in GRID_TEMPLATES:
            return GRID_TEMPLATES[name]
        if name in SPIRAL_TEMPLATES:
            return SPIRAL_TEMPLATES[name]
        return self._saved()[name]

    def save(self, layout: GridLayout | SpiralLayout) -> None:
        if (
            layout.name in GRID_TEMPLATES
            or layout.name in SPIRAL_TEMPLATES
            or not layout.name.strip()
        ):
            raise ValueError("save a template under a new name")
        saved = self._saved()
        saved[layout.name] = layout
        doc = {"layouts": [g.to_dict() for g in sorted(saved.values(), key=lambda g: g.name)]}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

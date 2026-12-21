"""Edit model behind the overlay viewer (build plan 6.1).

The viewer shows the automatic colonies; a click on a colony removes it, a
click elsewhere adds one, the count can be overridden with a number, and
every change can be undone. The model has no Qt: the screen turns mouse
clicks into image coordinates and calls :meth:`EditModel.click`.

What is stored (``store.add_correction``) is the difference to the automatic
result: added points, removed automatic points, an optional override and a
comment, so the automatic count and the correction both stay visible.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

ADDED_DIAMETER_PX = 0.0  # unknown size for a point the operator added


@dataclass(frozen=True, eq=False)  # identity: two colonies may share a position
class Point:
    x: float
    y: float
    d: float = ADDED_DIAMETER_PX  # diameter in pixels, 0 if unknown
    auto: bool = True

    def dist(self, x: float, y: float) -> float:
        return math.hypot(self.x - x, self.y - y)


@dataclass(frozen=True)
class _Action:
    kind: Literal["add", "remove", "override", "comment"]
    point: Point | None = None
    before: Any = None
    after: Any = None


@dataclass
class EditModel:
    auto_points: Sequence[Point]
    hit_radius_px: float = 12.0
    _added: list[Point] = field(default_factory=list)
    _removed: list[Point] = field(default_factory=list)
    override: int | None = None
    comment: str = ""
    _undo: list[_Action] = field(default_factory=list)
    _redo: list[_Action] = field(default_factory=list)

    # ------------------------------------------------------------ build
    @classmethod
    def from_colonies(
        cls, colonies: Iterable[Sequence[float]], hit_radius_px: float = 12.0
    ) -> EditModel:
        """From ``(x, y, diameter_px)`` triples, as ``DataStore.colony_points`` returns."""
        return cls([Point(float(c[0]), float(c[1]), float(c[2])) for c in colonies], hit_radius_px)

    @classmethod
    def from_correction(
        cls,
        colonies: Iterable[Sequence[float]],
        added: Iterable[Sequence[float]] = (),
        removed: Iterable[Sequence[float]] = (),
        override: int | None = None,
        comment: str = "",
        hit_radius_px: float = 12.0,
    ) -> EditModel:
        """Reopen a stored correction for further editing (undo starts empty)."""
        m = cls.from_colonies(colonies, hit_radius_px)
        for r in removed:
            p = m._nearest(m.auto_points, r[0], r[1], 1.0)
            if p is not None and p not in m._removed:
                m._removed.append(p)
        m._added = [Point(float(a[0]), float(a[1]), auto=False) for a in added]
        m.override, m.comment = override, comment
        return m

    # ------------------------------------------------------------- read
    @property
    def points(self) -> list[Point]:
        """Colonies as they are now: automatic ones not removed, then added ones."""
        return [p for p in self.auto_points if p not in self._removed] + list(self._added)

    @property
    def removed(self) -> list[Point]:
        return list(self._removed)

    @property
    def point_count(self) -> int:
        return len(self.auto_points) - len(self._removed) + len(self._added)

    @property
    def corrected_count(self) -> int:
        return self.override if self.override is not None else self.point_count

    @property
    def changed(self) -> bool:
        return bool(self._added or self._removed or self.override is not None or self.comment)

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def correction(self) -> dict[str, Any]:
        """Keyword arguments for ``DataStore.add_correction`` besides count id and user."""
        return {
            "corrected_count": self.point_count,
            "override_count": self.override,
            "added_points": [[round(p.x, 2), round(p.y, 2)] for p in self._added],
            "removed_points": [[round(p.x, 2), round(p.y, 2)] for p in self._removed],
            "comment": self.comment,
        }

    # ------------------------------------------------------------- edit
    @staticmethod
    def _nearest(points: Iterable[Point], x: float, y: float, radius: float) -> Point | None:
        best, best_d = None, math.inf
        for p in points:
            d = p.dist(x, y)
            if d <= max(radius, p.d / 2) and d < best_d:
                best, best_d = p, d
        return best

    def hit(self, x: float, y: float) -> Point | None:
        """The visible colony under ``(x, y)``, if any."""
        return self._nearest(self.points, x, y, self.hit_radius_px)

    def click(self, x: float, y: float) -> Literal["added", "removed"]:
        """Remove the colony under the click, or add one there."""
        p = self.hit(x, y)
        if p is not None:
            self.remove(p)
            return "removed"
        self.add(x, y)
        return "added"

    def add(self, x: float, y: float) -> Point:
        p = Point(float(x), float(y), auto=False)
        self._do(_Action("add", p))
        return p

    def remove(self, p: Point) -> None:
        if p not in self.points:
            raise ValueError("point is not shown")
        self._do(_Action("remove", p))

    def set_override(self, n: int | None) -> None:
        if n is not None and n < 0:
            raise ValueError("a count cannot be negative")
        if n != self.override:
            self._do(_Action("override", before=self.override, after=n))

    def set_comment(self, text: str) -> None:
        if text != self.comment:
            self._do(_Action("comment", before=self.comment, after=text))

    def _do(self, a: _Action) -> None:
        self._apply(a, forward=True)
        self._undo.append(a)
        self._redo.clear()

    def undo(self) -> bool:
        if not self._undo:
            return False
        a = self._undo.pop()
        self._apply(a, forward=False)
        self._redo.append(a)
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        a = self._redo.pop()
        self._apply(a, forward=True)
        self._undo.append(a)
        return True

    def _apply(self, a: _Action, forward: bool) -> None:
        if a.kind in ("add", "remove"):
            assert a.point is not None
            p = a.point
            adding = (a.kind == "add") == forward
            if p.auto:  # an automatic point: removing it lists it as removed
                if adding:
                    self._removed.remove(p)
                else:
                    self._removed.append(p)
            elif adding:
                self._added.append(p)
            else:
                self._added.remove(p)
        elif a.kind == "override":
            self.override = a.after if forward else a.before
        else:
            self.comment = a.after if forward else a.before

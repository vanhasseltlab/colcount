"""Build plan 6.1: the overlay edit model (add/remove/undo/override)."""

from __future__ import annotations

import pytest

from colcount.app.edit_model import EditModel, Point

AUTO = [(100.0, 100.0, 20.0), (200.0, 100.0, 10.0), (300.0, 300.0, 30.0)]


def test_click_removes_hit_or_adds() -> None:
    m = EditModel.from_colonies(AUTO, hit_radius_px=6)
    assert m.corrected_count == 3 and not m.changed
    assert m.click(108, 100) == "removed"  # inside the 20 px colony, outside hit radius
    assert m.click(150, 150) == "added"
    assert m.point_count == 3 and m.changed
    assert [(p.x, p.y) for p in m.removed] == [(100.0, 100.0)]
    assert m.click(151, 151) == "removed"  # the added point removed again
    assert m.point_count == 2
    c = m.correction()
    assert c["corrected_count"] == 2 and c["added_points"] == [] and c["override_count"] is None
    assert c["removed_points"] == [[100.0, 100.0]]


def test_nearest_point_wins() -> None:
    m = EditModel.from_colonies([(0, 0, 0), (5, 0, 0)], hit_radius_px=10)
    m.click(4, 0)
    assert [(p.x, p.y) for p in m.points] == [(0.0, 0.0)]


def test_undo_redo_everything() -> None:
    m = EditModel.from_colonies(AUTO)
    assert not m.can_undo and not m.undo()
    m.click(200, 100)
    m.add(10, 10)
    m.set_override(7)
    m.set_comment("smeared")
    assert (m.corrected_count, m.point_count, m.comment) == (7, 3, "smeared")
    for _ in range(4):
        assert m.undo()
    assert (m.corrected_count, m.comment, m.override) == (3, "", None)
    assert not m.changed and m.can_redo
    for _ in range(4):
        assert m.redo()
    assert (m.corrected_count, m.point_count, m.comment) == (7, 3, "smeared")
    m.undo()
    m.add(20, 20)  # a new edit clears redo
    assert not m.can_redo


def test_override_validation_and_noop() -> None:
    m = EditModel.from_colonies(AUTO)
    with pytest.raises(ValueError):
        m.set_override(-1)
    m.set_override(None)
    m.set_comment("")
    assert not m.can_undo
    with pytest.raises(ValueError):
        m.remove(Point(1, 1))


def test_reopen_stored_correction() -> None:
    m = EditModel.from_colonies(AUTO)
    m.click(300, 300)
    m.add(50, 60)
    m.set_comment("x")
    c = m.correction()
    again = EditModel.from_correction(AUTO, c["added_points"], c["removed_points"], None, "x")
    assert again.correction() == c
    assert again.point_count == 3 and not again.can_undo
    again.undo()  # nothing to undo
    again.click(50, 60)
    assert again.point_count == 2


def test_duplicate_positions_are_separate_colonies() -> None:
    m = EditModel.from_colonies([(10, 10, 4), (10, 10, 4)])
    m.click(10, 10)
    assert m.point_count == 1
    m.click(10, 10)
    assert m.point_count == 0
    m.undo()
    assert m.point_count == 1

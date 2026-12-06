"""Pending cuts for splitting one clip into several (the beats dialog's multi-cut), before any file is written."""

import pytest

from ezmvm.cut_plan import CutPlan


def plan(**kw):
    return CutPlan(duration=kw.pop("duration", 10.0), fps=kw.pop("fps", 25.0), **kw)


def test_cuts_snap_to_the_start_of_the_frame_shown_and_stay_sorted():
    p = plan()
    assert p.add(6.013) == 6.0
    assert p.add(2.05) == 2.04
    assert p.cuts == [2.04, 6.0]
    assert p.part_count == 3


def test_a_cut_on_a_frame_already_cut_is_not_added_twice():
    p = plan()
    p.add(3.0)
    p.add(3.01)
    assert p.cuts == [3.0]


def test_a_cut_must_leave_a_frame_on_each_side():
    p = plan()
    for t in (0.0, 0.01, 9.99, 10.0):
        with pytest.raises(ValueError):
            p.add(t)
    assert p.cuts == []


def test_toggle_adds_or_removes_the_cut_on_this_frame():
    p = plan()
    assert p.toggle(4.0) == ("added", 4.0)
    assert p.toggle(4.01) == ("removed", 4.0)
    assert p.cuts == []


def test_remove_near_takes_the_closest_cut_within_reach():
    p = plan(cuts=[2.0, 5.0])
    assert p.remove_near(4.0, within=0.5) is None
    assert p.remove_near(4.8, within=0.5) == 5.0
    assert p.cuts == [2.0]
    p.clear()
    assert p.cuts == [] and p.part_count == 1


def test_parts_lists_the_spans_the_clip_becomes():
    p = plan(cuts=[6.0, 2.0])
    assert p.cuts == [2.0, 6.0]  # given unsorted
    assert p.spans() == [(0.0, 2.0), (2.0, 6.0), (6.0, 10.0)]

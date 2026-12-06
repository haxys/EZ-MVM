"""Kristen's rule: a vertical clip never fills a square or horizontal panel (zoomed in that far it looks grainy).
Auto-fill avoids it; a clip placed there anyway is marked invalid, and the final render refuses it."""

from pathlib import Path

import numpy as np
import pytest

from ezmvm.autofill.pattern_fill import PatternFill
from ezmvm.config import Clip, Pattern, PatternStep, Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.footage import ClipFacts, InMemoryCatalog, fits_panel
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline, describe
from ezmvm.timeline.fit import misfits, slot_shapes

REG = default_registry()
BEATS = np.arange(0.0, 16.0, 0.5)


def project(tmp_path: Path, *names: str) -> Project:
    p = Project(base_dir=tmp_path, clips=[Clip(n) for n in names])
    p.transitions.pool = ["cut"]
    return p


def catalog(tmp_path: Path, **shapes: str) -> InMemoryCatalog:
    return InMemoryCatalog({tmp_path / f"{n}.mp4": ClipFacts(30.0, shape=s) for n, s in shapes.items()})


@pytest.mark.parametrize("clip,panel,ok", [
    ("vertical", "vertical", True), ("vertical", "square", False), ("vertical", "horizontal", False),
    ("horizontal", "vertical", True), ("square", "horizontal", True), (None, "horizontal", True)])
def test_fits_panel(clip, panel, ok):
    assert fits_panel(clip, panel) is ok


def test_slot_shapes_at_1080p():
    assert slot_shapes(REG, "single", 1920, 1080) == {0: "horizontal"}
    assert slot_shapes(REG, "triptych", 1920, 1080) == {0: "vertical", 1: "vertical", 2: "vertical"}
    assert slot_shapes(REG, "wide_left", 1920, 1080) == {0: "horizontal", 1: "vertical"}
    assert slot_shapes(REG, "single", 1080, 1080) == {0: "square"}


def test_placed_vertical_clip_in_a_wide_panel_is_marked_invalid(tmp_path):
    p = project(tmp_path, "tall.mp4")
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=8, slots=[SlotSpec(clip="tall.mp4")]),
        ShotSpec(beats=8, layout="wide_left", slots=[SlotSpec(clip="tall.mp4"), SlotSpec(label="x", color="#000")]),
        ShotSpec(beats=8, layout="triptych", slots=[SlotSpec(clip="tall.mp4")])])]
    tl = build_timeline(p, BEATS[:24], 12.0, REG, catalog=catalog(tmp_path, tall="vertical"))
    assert len(tl.shots) == 3
    assert tl.shots[0].slots[0].misfit == "Vertical clip in a horizontal panel"
    assert tl.shots[1].slots[0].misfit is not None
    assert tl.shots[2].slots[0].misfit is None  # a triptych column is tall: fine
    problems = misfits(tl)
    assert len(problems) == 2 and "tall.mp4 in shot 1" in problems[0] and "'wide'" in problems[1]
    assert "INVALID" in describe(tl)


def test_square_output_makes_full_frame_square(tmp_path):
    p = project(tmp_path)
    p.output.width = p.output.height = 1080
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[ShotSpec(slots=[SlotSpec(clip="tall.mp4")])])]
    tl = build_timeline(p, BEATS, 8.0, REG, catalog=catalog(tmp_path, tall="vertical"))
    assert tl.shots[0].slots[0].misfit == "Vertical clip in a square panel"


def test_auto_fill_keeps_vertical_clips_out_of_wide_panels(tmp_path):
    p = project(tmp_path, "tall1.mp4", "tall2.mp4", "wide.mp4")
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, every=2, layout="single")]
    tl = build_timeline(p, BEATS, 16.0, REG, catalog=catalog(tmp_path, tall1="vertical", tall2="vertical",
                                                                  wide="horizontal"))
    assert {sl.clip.name for sh in tl.shots for sl in sh.slots} == {"wide.mp4"}
    assert not misfits(tl)


def test_a_square_clip_can_stand_in_when_there_is_no_wide_one(tmp_path):
    p = project(tmp_path, "tall.mp4", "box.mp4")
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, every=4, layout="single")]
    tl = build_timeline(p, BEATS, 16.0, REG, catalog=catalog(tmp_path, tall="vertical", box="square"))
    assert {sl.clip.name for sh in tl.shots for sl in sh.slots} == {"box.mp4"}


def test_only_vertical_footage_for_a_wide_layout_is_flagged_not_hidden(tmp_path):
    p = project(tmp_path, "tall.mp4")
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, every=4, layout="single")]
    tl = build_timeline(p, BEATS, 16.0, REG, catalog=catalog(tmp_path, tall="vertical"))
    assert all(sl.misfit for sh in tl.shots for sl in sh.slots)


def test_a_column_carried_into_a_wide_panel_gets_a_wide_clip(tmp_path):
    """The left column continues into wide_left's wide panel, so auto-fill picks a clip that fits both."""
    p = project(tmp_path, "tall1.mp4", "tall2.mp4", "tall3.mp4", "wide1.mp4", "wide2.mp4")
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=4, layout="triptych"),
        ShotSpec(beats=4, layout="wide_left", slots=[SlotSpec(follow="left"), SlotSpec()])])]
    cat = catalog(tmp_path, tall1="vertical", tall2="vertical", tall3="vertical", wide1="horizontal",
                  wide2="horizontal")
    tl = build_timeline(p, BEATS, 8.0, REG, catalog=cat)
    left = tl.shots[0].slots[0].clip
    assert left is not None and left.name.startswith("wide")
    assert tl.shots[1].slots[0].clip == left
    assert not misfits(tl)


def test_a_vertical_clip_continued_into_a_wide_panel_is_invalid_there(tmp_path):
    p = project(tmp_path, "tall.mp4")
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=4, layout="triptych", slots=[SlotSpec(clip="tall.mp4")]),
        ShotSpec(beats=4, layout="wide_left", slots=[SlotSpec(follow="left"), SlotSpec(label="x", color="#000")])])]
    tl = build_timeline(p, BEATS, 8.0, REG, catalog=catalog(tmp_path, tall="vertical"))
    assert tl.shots[0].slots[0].misfit is None
    assert tl.shots[1].slots[0].misfit is not None


def test_patterns_need_a_clip_that_fits_every_panel_a_role_plays_in(tmp_path):
    p = project(tmp_path, "tall1.mp4", "tall2.mp4")
    fill = PatternFill(p, REG, catalog(tmp_path, tall1="vertical", tall2="vertical"))
    stays_tall = Pattern("t", [PatternStep("triptych", roles=["A", "B", "A2"])])
    goes_wide = Pattern("w", [PatternStep("wide_left", roles=["A", "B"])])
    carried = Pattern("c", [PatternStep("wide_right", roles=["A", "B"]), PatternStep("wide_left", roles=["B", "A"])])
    assert not fill._footage_ok(goes_wide, [2.0])
    assert not fill._footage_ok(carried, [2.0, 2.0])
    # Three tall roles on screen together but only two clips: not playable either, for another reason.
    assert not fill._footage_ok(stays_tall, [2.0])
    assert fill._footage_ok(Pattern("s", [PatternStep("split", roles=["A", "B"])]), [2.0])


def test_clip_bin_grays_out_vertical_clips_for_a_wide_selection(tmp_path):
    from ezmvm.app import bin_rows, selection_panel_shape
    from ezmvm.app.clip_bin import BinEntry
    p = project(tmp_path, "tall.mp4", "wide.mp4")
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=8, layout="single"), ShotSpec(beats=8, layout="wide_left"),
        ShotSpec(beats=8, layout="triptych")])]
    tl = build_timeline(p, BEATS[:24], 12.0, REG, catalog=catalog(tmp_path, tall="vertical", wide="horizontal"))
    shape = lambda k, j=None: selection_panel_shape(REG, tl, k, j, 1920, 1080)
    assert shape(0) == "horizontal"
    assert shape(1) is None and shape(1, 0) == "horizontal" and shape(1, 1) is None  # the narrow side is tall
    assert shape(2) is None and shape(None) is None
    entries = [BinEntry("/x/tall.mp4", "", shape="vertical"), BinEntry("/x/wide.mp4", "", shape="horizontal")]
    rows = bin_rows(entries, panel="horizontal")
    assert [r.entry.path for r in rows] == ["/x/wide.mp4", "/x/tall.mp4"]
    assert [r.dimmed for r in rows] == [False, True]
    assert not any(r.dimmed for r in bin_rows(entries))

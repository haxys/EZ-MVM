"""Unit tests for auto-fill's parts, on hand-made sections and drafts (no song, no footage)."""

import random

import numpy as np
import pytest

from ezmvm.autofill.draft import ShotDraft
from ezmvm.autofill.pattern_fill import PatternFill
from ezmvm.autofill.planning import Gap, GridFill, VariedFill, choose_filler, plan_section
from ezmvm.autofill.transitions import CycleChooser, SectionRandomChooser, TransitionPicker
from ezmvm.choreography import Project, SectionSpec, ShotSpec, SlotSpec, VarietySettings
from ezmvm.grid import Meter
from ezmvm.plugins import default_registry
from ezmvm.timeline import TimelineSection

REG = default_registry()


def section(start=0.0, end=8.0, bpm=120.0) -> TimelineSection:
    beats = np.arange(start, end - 1e-9, 60 / bpm)
    return TimelineSection("Verse", start, end, "#3b6fd8", beats, bpm, 0, Meter())


def draft(start, end, section=0, layout="single", **kw) -> ShotDraft:
    return ShotDraft(start, end, section, layout, kw.pop("slots", []), kw.pop("transition", None),
                     kw.pop("transition_duration", None), kw.pop("label", ""), **kw)


# ------------------------------------------------------------------ gap fillers
def test_filler_follows_the_variety_toggles():
    patterns = PatternFill.__new__(PatternFill)
    assert isinstance(choose_filler(None, None), GridFill)
    assert isinstance(choose_filler(VarietySettings(lengths=True), None), VariedFill)
    assert isinstance(choose_filler(VarietySettings(swing=True), patterns), VariedFill)
    assert choose_filler(VarietySettings(layouts=True), patterns) is patterns
    assert isinstance(choose_filler(VarietySettings(layouts=True), None), GridFill)  # no patterns loaded


def test_grid_fill_cuts_every_n_beats_and_numbers_on_from_explicit_shots():
    spec = SectionSpec("Verse", 0.0, layout="split")
    gap = Gap(0, spec, section(), 2.0, 5, 0, 4, 0.5, 2)
    shots = GridFill().fill(gap, VarietySettings(), random.Random(0))
    assert [(s.start, s.end) for s in shots] == [(2.0, 4.0), (4.0, 6.0), (6.0, 8.0)]
    assert [s.label for s in shots] == ["Verse 3", "Verse 4", "Verse 5"]
    assert {s.layout for s in shots} == {"split"} and all(s.spec_index is None for s in shots)


def test_varied_fill_keeps_phrase_lines():
    spec = SectionSpec("Verse", 0.0)
    gap = Gap(0, spec, section(end=16.0), 0.0, 1, 0, 4, 0.2, 0)  # beat 0 is "now": first beat after is 1
    shots = VariedFill().fill(gap, VarietySettings(lengths=True), random.Random(3))
    cuts = {round(s.start, 6) for s in shots}
    assert {0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0} <= cuts  # every 4-beat unit still cuts
    assert len(shots) > 8  # and some units were split


def test_plan_section_puts_explicit_shots_first(tmp_path):
    p = Project(base_dir=tmp_path)
    p.beats.min_shot = 0.25
    spec = SectionSpec("Verse", 0.0, shots=[ShotSpec(beats=3, slots=[SlotSpec(label="hero")])])
    drafts = plan_section(0, spec, section(), p, VarietySettings(), random.Random(0))
    assert (drafts[0].start, drafts[0].end, drafts[0].spec_index) == (0.0, 1.5, 0)
    assert drafts[1].start == 1.5 and drafts[1].spec_index is None and drafts[-1].end == 8.0


# ------------------------------------------------------------------ transitions
def test_cycle_counts_from_each_sections_first_shot():
    drafts = [draft(0, 1, 0), draft(1, 2, 0), draft(2, 3, 1), draft(3, 4, 1)]
    picks = [CycleChooser().choose(["a", "b"], k, drafts) for k in range(4)]
    assert picks == ["a", "b", "a", "b"]


def test_section_random_picks_ignore_other_sections(tmp_path):
    """Removing a shot in section A leaves section B's transitions as they were."""
    p = Project(base_dir=tmp_path)
    one = [draft(0, 1, 0), draft(1, 2, 0), draft(2, 3, 1), draft(3, 4, 1)]
    two = [draft(0, 1, 0), draft(1, 2, 1), draft(2, 3, 1)]  # section 0 lost a shot
    pool = ["a", "b", "c", "d", "e"]
    first = SectionRandomChooser(p, ["A", "B"])
    a = [first.choose(pool, k, one) for k in (2, 3)]
    second = SectionRandomChooser(p, ["A", "B"])
    b = [second.choose(pool, k, two) for k in (1, 2)]
    assert a == b


def test_picker_precedence_and_durations(tmp_path):
    p = Project(base_dir=tmp_path)
    p.transitions.pool, p.transitions.duration, p.transitions.layout_change_duration = ["fade"], 0.4, 0.6
    p.transitions.unit = "seconds"
    specs = [SectionSpec("A", 0.0)]
    drafts = [draft(0, 2, transition="wipeleft"), draft(2, 4), draft(4, 6, layout="triptych"), draft(6, 6.5)]
    picker = TransitionPicker(p, specs, [VarietySettings()], ["A"], REG)
    names = picker.names(drafts)
    assert names == ["wipeleft", "columns_in", "center_expand", None]
    assert [picker.duration(k, n, drafts) for k, n in enumerate(names)] == [0.4, 0.6, 0.25, 0.0]


def test_unknown_mode_fails_only_when_a_pool_pick_is_needed(tmp_path):
    p = Project(base_dir=tmp_path)
    p.transitions.mode = "shuffle"
    specs = [SectionSpec("A", 0.0)]
    picker = TransitionPicker(p, specs, [VarietySettings()], ["A"], REG)
    assert picker.names([draft(0, 2, transition="cut"), draft(2, 4)]) == ["cut", None]
    with pytest.raises(ValueError, match="cycle' or 'random"):
        picker.names([draft(0, 2), draft(2, 4)])
    mixed = TransitionPicker(p, specs, [VarietySettings(transitions=True)], ["A"], REG)
    assert mixed.names([draft(0, 2), draft(2, 4)])[0] == "fade"


def test_lengths_in_beats_follow_each_transition_and_the_local_tempo(tmp_path):
    p = Project(base_dir=tmp_path)  # unit = "beats" by default
    p.transitions.pool = ["fade"]
    specs = [SectionSpec("A", 0.0)]
    # 120 BPM (0.5 s a beat) up to 8 s, then 60 BPM (1 s a beat).
    beats = np.concatenate([np.arange(0, 8, 0.5), np.arange(8, 20, 1.0)])
    drafts = [draft(0, 4), draft(4, 8, layout="triptych"), draft(8, 12), draft(12, 16, layout="triptych"),
              draft(16, 20)]
    picker = TransitionPicker(p, specs, [VarietySettings()], ["A"], REG, beats)
    names = ["column_cascade", "fade", "center_collapse", "fade", None]
    lengths = [picker.duration(k, n, drafts) for k, n in enumerate(names)]
    # cascade 3 beats at 120; fade 1 beat, collapse 2 beats, fade 1 beat at 60; nothing after the last
    assert lengths == [1.5, 1.0, 2.0, 1.0, 0.0]
    p.transitions.beat_lengths = {"fade": 0.5}
    assert picker.duration(0, "fade", drafts) == 0.25
    # Never more than half of either shot.
    p.transitions.beat_lengths = {"fade": 16}
    assert picker.duration(0, "fade", drafts) == 2.0


def test_lengths_in_beats_fall_back_to_seconds_without_beats(tmp_path):
    p = Project(base_dir=tmp_path)
    p.transitions.duration = 0.4
    picker = TransitionPicker(p, [SectionSpec("A", 0.0)], [VarietySettings()], ["A"], REG)
    assert picker.duration(0, "fade", [draft(0, 2), draft(2, 4)]) == 0.4

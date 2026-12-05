"""Bars run on across section boundaries: a section start never shifts the downbeats (Kristen's bug: a
section placed a hair after the bar-10 downbeat restarted the count at the next beat)."""

import numpy as np

from ezmvm.config import Project, SectionSpec
from ezmvm.timeline.sections import resolve_sections

DUR = 40.0
BEATS = np.arange(0.0, DUR, 0.5)  # 120 BPM, a downbeat every 2 s


def sections(tmp_path, specs, ts="4/4", beats=BEATS):
    p = Project(base_dir=tmp_path)
    p.beats.time_signature = ts
    p.sections = specs
    return resolve_sections(p, beats, DUR)[1]


def all_downbeats(secs):
    return np.concatenate([s.downbeats for s in secs])


def test_boundary_on_a_downbeat_keeps_the_grid(tmp_path):
    secs = sections(tmp_path, [SectionSpec("A", 0.0), SectionSpec("B", 18.0)])
    assert list(all_downbeats(secs)) == list(np.arange(0.0, DUR, 2.0))
    assert (secs[1].bar_phase, secs[1].first_bar) == (0, 10)


def test_boundary_a_hair_after_the_downbeat(tmp_path):
    # The beat at 18.0 stays in A; B starts on the next beat, which must not become a "one".
    secs = sections(tmp_path, [SectionSpec("A", 0.0), SectionSpec("B", 18.03)])
    assert list(all_downbeats(secs)) == list(np.arange(0.0, DUR, 2.0))
    assert secs[0].downbeats[-1] == 18.0 and secs[0].first_bar + len(secs[0].downbeats) - 1 == 10
    assert (secs[1].downbeats[0], secs[1].bar_phase, secs[1].first_bar) == (20.0, 3, 11)


def test_boundary_off_the_bar(tmp_path):
    # A section starting on beat 3 of a bar continues the grid rather than restarting it.
    secs = sections(tmp_path, [SectionSpec("A", 0.0), SectionSpec("B", 19.0), SectionSpec("C", 25.0)])
    assert list(all_downbeats(secs)) == list(np.arange(0.0, DUR, 2.0))


def test_section_bpm_grid_continues_the_bars(tmp_path):
    # B has its own (fixed) 120 BPM grid phased to the detected beats: same bars as before.
    secs = sections(tmp_path, [SectionSpec("A", 0.0), SectionSpec("B", 18.03, bpm=120.0)])
    assert list(all_downbeats(secs)) == list(np.arange(0.0, DUR, 2.0))


def test_grid_anchors_on_first_section_starting_on_a_beat(tmp_path):
    # The song opens on a 1-beat pickup (0.0); the intro section is placed on the "one" at 0.5.
    secs = sections(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("Verse", 0.5), SectionSpec("Chorus", 16.6)])
    assert list(all_downbeats(secs)) == list(np.arange(0.5, DUR, 2.0))
    assert len(secs[0].downbeats) == 0 and secs[1].first_bar == 1
    assert secs[2].downbeats[0] == 18.5  # Chorus started a hair after beat 16.5: bars run on


def test_time_signature_change_starts_a_new_bar(tmp_path):
    secs = sections(tmp_path, [SectionSpec("A", 0.0), SectionSpec("Odd bar", 19.0, time_signature="2/4"),
                               SectionSpec("B", 20.0)])
    assert list(secs[1].downbeats) == [19.0]
    assert list(secs[2].downbeats[:3]) == [20.0, 22.0, 24.0]  # bars count from B's first beat again
    assert [s.first_bar for s in secs] == [1, 11, 12]


def test_suggested_sections_with_pickup(tmp_path):
    # Suggest sections: a pickup section, then sections on detected downbeats (phase 2 here).
    secs = sections(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A", 1.0), SectionSpec("B", 17.0)])
    assert list(all_downbeats(secs)) == list(np.arange(1.0, DUR, 2.0))


def test_three_four(tmp_path):
    secs = sections(tmp_path, [SectionSpec("A", 0.0), SectionSpec("B", 9.02)], ts="3/4")
    assert list(all_downbeats(secs)) == list(np.arange(0.0, DUR, 1.5))

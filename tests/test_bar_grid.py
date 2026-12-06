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


# Kristen's bug: the lead-in ends a little *after* the drop. The drop beat then falls in the lead-in (or isn't
# a detected beat there at all), the next section opens with nearly a full beat of silence, and its second
# beat got counted as the "one". The drop must stay the "one".
NOISY = np.concatenate([[0.37, 1.1], np.arange(2.0, DUR, 0.5)])  # stray beats in the lead-in, drop at 2.0


def test_section_starting_just_after_the_drop_keeps_the_drop_as_one(tmp_path):
    secs = sections(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A", 2.08)], beats=NOISY)
    assert secs[1].beats[0] == 2.5
    assert list(secs[1].downbeats[:3]) == [4.0, 6.0, 8.0]
    assert (secs[1].bar_phase, secs[1].first_bar) == (3, 2)


def test_section_starting_just_before_the_drop_still_works(tmp_path):
    secs = sections(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A", 1.97)], beats=NOISY)
    assert list(secs[1].downbeats[:3]) == [2.0, 4.0, 6.0]


def test_late_start_with_its_own_bpm_grid_and_no_drop_beat_detected(tmp_path):
    # The drop wasn't detected; A sets its own BPM, so its grid starts a beat after the drop.
    beats = np.concatenate([[0.37, 1.1], np.arange(2.5, DUR, 0.5)])
    secs = sections(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A", 2.03, bpm=120.0)], beats=beats)
    assert secs[1].beats[0] == 2.5
    assert list(secs[1].downbeats[:2]) == [4.0, 6.0]


def test_section_starting_mid_beat_is_not_stretched(tmp_path):
    # Half a beat of gap is a real offbeat start, not a late drop: the grid counts from A's first beat.
    secs = sections(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A", 2.25)], beats=np.arange(2.5, DUR, 0.5))
    assert secs[1].downbeats[0] == 2.5


def test_meter_change_starting_just_after_its_downbeat(tmp_path):
    secs = sections(tmp_path, [SectionSpec("A", 0.0), SectionSpec("Waltz", 20.08, time_signature="3/4")])
    assert list(secs[1].downbeats[:2]) == [21.5, 23.0]  # the "one" was 20.0, in A

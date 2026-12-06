"""Missed beats (Kristen, 2026-12-06).

Beat detectors miss beats where the music goes quiet. Bars are counted beat by beat, so one missed beat put
every later downbeat a beat late: with the first key beat set at a soft spot, the third beat was counted as
the second and bar 1 ended a beat too late. Where the tempo is well established, a gap that is (nearly) a
whole number of beats long gets its missing beats back, evenly spaced between the beats either side, even
across a silent bar. Real detected beats are kept, nothing is added before the first or after the last beat,
and a gap that isn't a whole number of beats, or where the tempo changes, is left alone (key beats fix those).
"""

import numpy as np

from ezmvm.config import Project, SectionSpec
from ezmvm.timeline.missed_beats import fill_missed_beats
from ezmvm.timeline.sections import resolve_sections

P = 60 / 129  # Kristen's song: 129 BPM


def test_a_full_grid_is_left_alone():
    beats = np.arange(0.5, 20, 0.5)
    assert np.array_equal(fill_missed_beats(beats), beats)


def test_one_missed_beat_comes_back_between_its_neighbours():
    beats = np.delete(np.arange(0.5, 20, 0.5), 10)  # 5.5 s missing
    out = fill_missed_beats(beats)
    assert np.allclose(out, np.arange(0.5, 20, 0.5))


def test_a_silent_bar_is_filled():
    full = np.arange(0.5, 30, 0.5)
    beats = np.delete(full, range(20, 24))  # a whole 4/4 bar of silence
    assert np.allclose(fill_missed_beats(beats), full)


def test_filled_beats_follow_the_neighbours_not_the_average_tempo():
    # The gap is a little short of two beats (beats drift): the filled beat sits halfway, not a period on.
    beats = np.concatenate([np.arange(0, 5, 0.5), 5.45 + np.arange(10) * 0.5])  # 4.5 -> 5.45 (0.95 s)
    out = fill_missed_beats(beats)
    assert len(out) == len(beats) + 1 and np.isclose(out[10], 4.975)
    assert set(np.round(beats, 6)) <= set(np.round(out, 6))  # every detected beat is kept


def test_a_gap_of_one_and_a_half_beats_is_left_alone():
    beats = np.concatenate([np.arange(0, 5, 0.5), 5.25 + np.arange(10) * 0.5])  # 4.5 -> 5.25
    assert np.array_equal(fill_missed_beats(beats), beats)


def test_no_fill_across_a_tempo_change():
    slow = np.arange(0, 6, 0.6)  # 100 BPM
    fast = slow[-1] + 1.0 + np.arange(12) * 0.4  # gap of 1.0 s, then 150 BPM
    beats = np.concatenate([slow, fast])
    assert np.array_equal(fill_missed_beats(beats), beats)


def test_too_few_beats_to_know_the_tempo():
    assert np.array_equal(fill_missed_beats(np.array([1.0, 2.0])), [1.0, 2.0])
    assert len(fill_missed_beats(np.array([]))) == 0


def test_bar_one_ends_on_time_after_a_missed_second_beat(tmp_path):
    """The screenshot: key beat 1 at 1.731 s, beat 2 never detected, beats from 2.62 s on."""
    key = 1.731
    detected = np.concatenate([[0.8, 1.27], key + P * np.arange(2, 40)])
    p = Project(base_dir=tmp_path)
    p.sections = [SectionSpec("Lead-in", 0.0), SectionSpec("A1 · high", key)]
    p.beats.key_beats = [key]
    _, secs = resolve_sections(p, detected, 25.0)
    a1 = secs[1]
    assert np.isclose(a1.beats[1], key + P, atol=0.01)  # the missing beat 2
    assert np.isclose(a1.downbeats[1], key + 4 * P, atol=0.01)  # bar 2 starts on the 5th beat


def test_a_gap_well_off_a_whole_number_of_beats_is_left_alone():
    beats = np.concatenate([np.arange(0, 5, 0.5), 5.9 + np.arange(10) * 0.5])  # 4.5 -> 5.9: 2.8 beats
    assert np.array_equal(fill_missed_beats(beats), beats)

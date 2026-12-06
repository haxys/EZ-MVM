"""Key beats: points the beat grid is lined up to (Kristen, 2026-12-06).

The first key beat is the song's first beat: detection starts there and bar 1 starts there. A Lead-in
section ends on it. Later key beats re-align the grid where a dynamic song pauses or shifts. Between two key
beats the detected beats move together so one lands exactly on the key beat; every key beat forces a cut.
With no key beats (and no lead-in) nothing changes.
"""

import numpy as np
import pytest

from ezmvm import edit
from ezmvm.config import Project, SectionSpec
from ezmvm.media import ProbeCatalog
from ezmvm.plugins import default_registry
from ezmvm.storage import parse_project, project_to_dict
from ezmvm.timeline import build_timeline
from ezmvm.timeline.key_beats import anchor_beats, first_beat, key_beats, lead_in_end
from ezmvm.timeline.sections import resolve_sections

DUR = 40.0
BEATS = np.arange(0.25, DUR, 0.5)  # 120 BPM, starting a quarter of a second in


def project(tmp_path, sections=(), keys=()):
    p = Project(base_dir=tmp_path)
    p.sections = list(sections)
    p.beats.key_beats = list(keys)
    return p


def shots(p, beats=BEATS):
    tl = build_timeline(p, beats, DUR, default_registry(), footage=False, catalog=ProbeCatalog())
    return [round(s.start, 3) for s in tl.shots]


# ------------------------------------------------------------------ which key beats
def test_none_by_default(tmp_path):
    assert key_beats(project(tmp_path)) == [] and first_beat(project(tmp_path)) is None


def test_lead_in_end_is_the_first_beat(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A1 · high", 1.8)])
    assert lead_in_end(p) == 1.8 and key_beats(p) == [1.8]


@pytest.mark.parametrize("name", ["Lead-in", "lead in", "LEADIN", " Lead-In "])
def test_lead_in_name_is_forgiving(tmp_path, name):
    assert lead_in_end(project(tmp_path, [SectionSpec(name, 0.0), SectionSpec("Verse", 2.0)])) == 2.0


def test_only_a_first_section_is_a_lead_in(tmp_path):
    p = project(tmp_path, [SectionSpec("Intro", 0.0), SectionSpec("Lead-in", 2.0), SectionSpec("Verse", 4.0)])
    assert lead_in_end(p) is None
    assert lead_in_end(project(tmp_path, [SectionSpec("Lead-in", 0.0)])) is None  # nothing after it


def test_hand_set_keys_are_sorted_and_join_the_lead_in(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("Verse", 1.8)], keys=[30.0, 12.5])
    assert key_beats(p) == [1.8, 12.5, 30.0]


def test_a_hand_set_key_before_the_lead_in_end_is_the_first_beat(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("Verse", 1.8)], keys=[1.2])
    assert key_beats(p) == [1.2]


# ------------------------------------------------------------------ lining the beats up
def test_no_keys_keeps_the_detected_beats():
    assert np.array_equal(anchor_beats(BEATS, []), BEATS)


def test_first_key_shifts_every_beat_onto_it():
    out = anchor_beats(BEATS, [2.22])  # detection 30 ms late everywhere
    assert out[0] == 2.22 and np.allclose(out, np.arange(2.22, DUR - 0.03, 0.5))


def test_beats_before_the_first_key_are_ignored():
    out = anchor_beats(BEATS, [10.25])
    assert out[0] == 10.25 and len(out) == len(BEATS) - 20


def test_between_beats_moves_to_the_nearer_one():
    out = anchor_beats(BEATS, [3.45])  # 0.2 s after the beat at 3.25: everything 0.2 s later
    assert out[0] == 3.45 and np.allclose(out[1:4], [3.95, 4.45, 4.95])


def test_in_silence_the_key_is_added_as_a_beat():
    beats = np.concatenate([[0.5, 1.0], np.arange(6.0, 12.0, 0.5)])
    out = anchor_beats(beats, [3.0])
    assert out[0] == 3.0 and np.allclose(out[1:3], [6.0, 6.5])


def test_no_beats_at_all():
    assert list(anchor_beats(np.array([]), [1.0, 5.0])) == [1.0, 5.0]


def test_shifted_beats_stay_inside_the_song():
    out = anchor_beats(BEATS, [0.45], duration=39.9)  # +0.2 s: 39.75 -> 39.95
    assert out[0] == 0.45 and out.max() < 39.9


def test_a_later_key_realigns_only_from_there_on():
    # The song stops and comes back in 0.2 s later than the old grid: beats before 20.45 keep their
    # timing, from 20.45 on they follow the new key.
    out = anchor_beats(BEATS, [0.25, 20.45])
    assert np.allclose(out[out < 20.0], np.arange(0.25, 20.0, 0.5))
    assert np.allclose(out[out >= 20.0], np.arange(20.45, DUR, 0.5)[:len(out[out >= 20.0])])


def test_beats_crowding_the_next_key_give_way():
    # The key at 20.0 sits between the detected 19.75 and 20.25; neither may stay within half a beat of it.
    out = anchor_beats(BEATS, [0.25, 20.0])
    near = out[(out > 19.5) & (out < 20.5)]
    assert list(near) == [20.0]
    assert np.min(np.diff(out)) >= 0.25 - 1e-9


# ------------------------------------------------------------------ the timeline uses them
def test_bar_one_starts_on_the_first_key(tmp_path):
    # A pickup section ("Intro") before the "one" would normally anchor the bars on Verse; a key beat set on
    # the song's second beat makes that beat the "one" instead.
    p = project(tmp_path, [SectionSpec("Intro", 0.0), SectionSpec("Verse", 2.25)], keys=[0.75])
    secs = resolve_sections(p, BEATS, DUR)[1]
    b = secs[0].beats
    assert b[b >= 0.75][0] == 0.75 and secs[0].downbeats[0] == 0.75 and secs[0].first_bar == 1
    assert list(b[b < 0.75]) == [0.25]  # the lead-up: one beat before bar 1, too short for a bar number
    assert list(secs[1].downbeats[:2]) == [2.75, 4.75]


def test_lead_in_has_only_lead_up_beats_and_bar_one_follows_it(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A1", 1.25)])
    lead, a1 = resolve_sections(p, BEATS, DUR)[1]
    assert np.allclose(lead.beats, [0.25, 0.75]) and len(lead.downbeats) == 0
    assert a1.beats[0] == 1.25 and a1.downbeats[0] == 1.25 and a1.first_bar == 1


def test_a_lead_in_end_picks_a_detected_beat_and_moves_nothing(tmp_path):
    # Dragged by eye a hair after the drop at 2.0: the drop is the first beat, and no beat moves. The stray
    # beats detected in the lead-in are ignored: the lead-up is counted back from the drop instead.
    noisy = np.concatenate([[0.37, 1.1], np.arange(2.0, DUR, 0.5)])
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A", 2.08)])
    lead, a = resolve_sections(p, noisy, DUR)[1]
    assert np.allclose(lead.beats, [0.0, 0.5, 1.0, 1.5, 2.0]) and lead.downbeats[0] == 0.0
    assert lead.first_bar == 0 and lead.downbeats[1] == 2.0
    assert np.allclose(a.beats[:3], [2.5, 3.0, 3.5])


def test_without_keys_the_bar_grid_rule_is_unchanged(tmp_path):
    secs = resolve_sections(project(tmp_path, [SectionSpec("Intro", 0.0), SectionSpec("Verse", 2.25)]), BEATS, DUR)[1]
    assert secs[0].beats[0] == 0.25 and secs[1].downbeats[0] == 2.25


def test_a_section_starting_on_a_later_key_starts_a_new_bar(tmp_path):
    # Bars from 0.25 put downbeats at 18.25 and 20.25; the song comes back in on 19.25, a key beat, where
    # section B starts: B's bar 1 is there.
    p = project(tmp_path, [SectionSpec("A", 0.0), SectionSpec("B", 19.25)], keys=[0.25, 19.25])
    a, b = resolve_sections(p, BEATS, DUR)[1]
    assert a.downbeats[-1] == 18.25
    assert b.downbeats[0] == 19.25 and b.first_bar == a.first_bar + len(a.downbeats)


def test_section_bpm_grid_follows_the_key(tmp_path):
    sec = resolve_sections(project(tmp_path, [SectionSpec("Song", 0.0, bpm=120.0)], keys=[0.2]), BEATS, DUR)[1][0]
    assert sec.beats[0] == pytest.approx(0.2) and np.allclose(np.diff(sec.beats), 0.5)


def test_a_key_beat_rephases_a_tapped_section_grid(tmp_path):
    # Tap tempo set the section's own phase (first_beat 0.0); a key beat later on wins from there.
    p = project(tmp_path, [SectionSpec("Song", 0.0, bpm=120.0, first_beat=0.0)], keys=[0.0, 10.2])
    sec = resolve_sections(p, BEATS, DUR)[1][0]
    assert np.allclose(sec.beats[sec.beats < 10.0], np.arange(0.0, 10.0, 0.5))
    assert np.allclose(sec.beats[sec.beats >= 10.0], np.arange(10.2, DUR, 0.5))


def test_section_bpm_grid_before_the_first_beat_is_the_lead_up(tmp_path):
    sec = resolve_sections(project(tmp_path, [SectionSpec("Song", 0.0, bpm=120.0)], keys=[1.2]), BEATS, DUR)[1][0]
    assert np.allclose(sec.beats[:4], [0.2, 0.7, 1.2, 1.7])


def test_sections_list_the_keys_inside_them(tmp_path):
    p = project(tmp_path, [SectionSpec("A", 0.0), SectionSpec("B", 20.25)], keys=[0.25, 10.25, 20.25])
    a, b = resolve_sections(p, BEATS, DUR)[1]
    assert a.keys == [0.25, 10.25] and b.keys == []  # B starts on its key: nothing to cut inside


def test_auto_fill_cuts_on_the_first_key_and_counts_from_it(tmp_path):
    # 0..3.3 is the lead-up (bar 0 from 1.3); then a cut every 4 beats (2 s) from 3.3.
    assert shots(project(tmp_path, keys=[3.3]))[:5] == [0.0, 1.3, 3.3, 5.3, 7.3]


def test_auto_fill_restarts_its_phrases_on_a_later_key(tmp_path):
    starts = shots(project(tmp_path, keys=[0.25, 11.0]))
    assert 11.0 in starts
    after = [s for s in starts if s >= 11.0]
    assert after[:3] == [11.0, 13.0, 15.0]


def test_lead_in_gets_its_own_shot(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A1", 1.25)])
    assert shots(p)[:3] == [0.0, 1.25, 3.25]


# ------------------------------------------------------------------ editing and saving
def test_add_and_remove(tmp_path):
    p = project(tmp_path)
    assert edit.add_key_beat(p, 12.3456, DUR) == 12.346
    assert edit.add_key_beat(p, 12.36, DUR) == 12.346  # that close: the same key beat
    assert edit.add_key_beat(p, 3.0, DUR) == 3.0
    assert p.beats.key_beats == [3.0, 12.346]
    assert edit.remove_key_beat(p, 12.33) and p.beats.key_beats == [3.0]


def test_the_lead_in_end_cant_be_removed(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A1", 1.8)])
    assert not edit.remove_key_beat(p, 1.8) and key_beats(p) == [1.8]


def test_keys_are_kept_inside_the_song(tmp_path):
    p = project(tmp_path)
    assert edit.add_key_beat(p, -1.0, DUR) == 0.0
    assert edit.add_key_beat(p, 99.0, DUR) < DUR


def test_nudge_a_key(tmp_path):
    p = project(tmp_path, keys=[1.0, 10.0])
    assert edit.move_key_beat(p, 1, 10.03, DUR) == 10.03 and p.beats.key_beats == [1.0, 10.03]


def test_key_beat_near(tmp_path):
    p = project(tmp_path, keys=[1.0, 10.0])
    assert edit.key_beat_near(p, 10.02) == 1 and edit.key_beat_near(p, 5.0) is None
    assert edit.key_beat_near(p, 5.0, within=10) in (0, 1)


def test_nudging_the_first_beat_moves_the_lead_in_end(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A1", 1.8), SectionSpec("B1", 20.0)])
    assert edit.move_key_beat(p, 0, 1.734, DUR) == 1.734
    assert p.sections[1].start == 1.734 and key_beats(p) == [1.734]
    assert p.beats.key_beats == [1.734]  # nudged by hand: now exact, no longer snapped to a detected beat


def test_moving_the_lead_in_end_moves_a_key_set_there(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A1", 1.8), SectionSpec("B1", 20.0)],
                keys=[1.8, 30.0])
    edit.move_section_start(p, 1, 2.3, DUR)
    assert p.beats.key_beats == [2.3, 30.0]
    edit.move_section_start(p, 2, 21.0, DUR)  # any other boundary leaves them alone
    assert p.beats.key_beats == [2.3, 30.0]


def test_key_beats_round_trip_through_the_project_file(tmp_path):
    p = project(tmp_path, keys=[1.25, 60.5])
    assert project_to_dict(p)["beats"]["key_beats"] == [1.25, 60.5]
    assert parse_project("[beats]\nkey_beats = [1.25, 60.5]\n").beats.key_beats == [1.25, 60.5]
    assert "key_beats" not in project_to_dict(project(tmp_path))["beats"]


# ------------------------------------------------------------------ CLI
def test_cli_beats_with_a_key_beat(media, capsys):
    from ezmvm.cli import main
    assert main(["beats", str(media / "song.wav"), "-k", "1.03", "--list"]) == 0
    out = capsys.readouterr().out
    assert "First beat 1.030s" in out
    listed = [float(x) for x in out.splitlines()[2:]]
    assert listed[0] == 1.03 and np.allclose(np.diff(listed), 0.5, atol=0.03)


def test_cli_keybeats_edits_the_project(media, tmp_path, capsys):
    from ezmvm.cli import main
    from ezmvm.storage import load_project, save_project
    path = tmp_path / "p.toml"
    p = Project(base_dir=tmp_path)
    p.audio.path = str(media / "song.wav")
    save_project(p, path)
    assert main(["keybeats", str(path), "--add", "1.0", "--add", "4.0"]) == 0
    assert load_project(path).beats.key_beats == [1.0, 4.0]
    assert main(["keybeats", str(path), "--move", "4.0", "4.02", "--remove", "1.0"]) == 0
    assert load_project(path).beats.key_beats == [4.02]
    capsys.readouterr()
    assert main(["keybeats", str(path)]) == 0
    assert "4.020  (first beat)" in capsys.readouterr().out
    assert main(["beats", "--project", str(path)]) == 0
    assert "First beat 4.020s" in capsys.readouterr().out


# ------------------------------------------------------------------ the lead-up (Kristen, 2026-12-06)
# With the first key beat well into the song, the beats before it are projected back from it at the song's
# tempo and counted back: in 4/4 the bar ending on bar 1 is bar 0 (the pickup bar, as in sheet music), the
# one before it bar -1. They are real beats: auto-fill cuts on them, its phrases counted back from bar 1.
def test_beats_are_projected_back_from_the_first_key(tmp_path):
    sec = resolve_sections(project(tmp_path, keys=[10.25]), BEATS, DUR)[1][0]
    assert np.allclose(sec.lead_beats, np.arange(0.25, 10.25, 0.5))
    assert np.allclose(sec.beats, np.arange(0.25, DUR, 0.5)) and sec.lead_until == 10.25


def bars(sec):
    return [(round(float(t), 3), n) for n, t in enumerate(sec.downbeats, start=sec.first_bar)]


def test_lead_up_bars_count_back_from_bar_zero(tmp_path):
    sec = resolve_sections(project(tmp_path, keys=[9.75]), BEATS, DUR)[1][0]
    assert bars(sec)[:6] == [(1.75, -3), (3.75, -2), (5.75, -1), (7.75, 0), (9.75, 1), (11.75, 2)]
    assert np.isclose(sec.beats[0], 0.25)  # 0.25-1.75 is a partial bar: no number


def test_lead_up_uses_the_first_beats_tempo_and_meter(tmp_path):
    beats = np.arange(6.0, DUR, 0.6)  # 100 BPM, nothing detected before the key
    p = project(tmp_path, keys=[6.0])
    p.beats.time_signature = "3/4"
    sec = resolve_sections(p, beats, DUR)[1][0]
    assert np.allclose(sec.lead_beats, np.arange(0.0, 6.0, 0.6)[-10:], atol=1e-6)
    assert [(t, n) for t, n in bars(sec)][:4] == [(0.6, -2), (2.4, -1), (4.2, 0), (6.0, 1)]


def test_lead_up_lands_in_the_lead_in_section(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A1", 4.25)])
    lead, a1 = resolve_sections(p, BEATS, DUR)[1]
    assert np.allclose(lead.beats, np.arange(0.25, 4.25, 0.5))
    assert bars(lead) == [(0.25, -1), (2.25, 0)] and bars(a1)[0] == (4.25, 1) and len(a1.lead_beats) == 0


def test_no_lead_up_without_room_for_a_beat_or_without_keys(tmp_path):
    assert len(resolve_sections(project(tmp_path, keys=[0.25]), BEATS, DUR)[1][0].lead_beats) == 0
    assert len(resolve_sections(project(tmp_path), BEATS, DUR)[1][0].lead_beats) == 0


def test_auto_fill_cuts_the_lead_up_on_bars_counted_back_from_bar_one(tmp_path):
    # Key at 9.75: bars start at 1.75, 3.75, 5.75, 7.75 before it (0.25-1.75 is a partial bar).
    assert shots(project(tmp_path, keys=[9.75]))[:7] == [0.0, 1.75, 3.75, 5.75, 7.75, 9.75, 11.75]


def test_auto_fill_cuts_a_lead_in_section_on_its_bars(tmp_path):
    p = project(tmp_path, [SectionSpec("Lead-in", 0.0), SectionSpec("A1", 4.25)])
    assert shots(p)[:4] == [0.0, 2.25, 4.25, 6.25]


def test_lead_up_shows_in_the_cli_timeline(tmp_path):
    from ezmvm.timeline.model import describe
    tl = build_timeline(project(tmp_path, keys=[10.25]), BEATS, DUR, default_registry(), footage=False,
                        catalog=ProbeCatalog())
    assert "lead-up: 20 beats before the first beat, from bar -4" in describe(tl)

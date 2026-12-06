"""Steady beat grid (Kristen, 2026-12-06).

In a song whose heavy bass drum is syncopated and whose real beat is a quiet (sometimes silent) cymbal, the
detector finds the right tempo but its beats get pulled onto the drum hits. Key beats used to shift the
detected beats, so the grid still bent to the drum. With `[beats] grid = "steady"` the beats are laid out
evenly from the key beats at the song's tempo (fitted from the detected beats, or `[beats] bpm`); detected
hits no longer move them. Between two key beats the spacing is fitted so both land on a beat.
"""

import subprocess
import sys

import numpy as np
from ezmvm import edit
from ezmvm.builtin.beats import SpectralBeatDetector
from ezmvm.config import Project, SectionSpec
from ezmvm.grid import fitted_period
from ezmvm.storage import parse_project, project_to_dict
from ezmvm.timeline.beat_grid import STEADY, song_beats, steady_beats
from ezmvm.timeline.sections import resolve_sections

P = 0.5      # 120 BPM
DUR = 40.0
TRUE = np.arange(1.0, DUR, P)  # the real beats: the cymbal


def pulled(beats=TRUE, seed=3):
    """Detected beats as a syncopated kick leaves them: the right tempo, but every few beats dragged up to a
    quarter of a beat towards a drum hit, and the per-beat spacing quantised like the spectral tracker's."""
    rng = np.random.default_rng(seed)
    pull = np.where(rng.random(len(beats)) < 0.4, rng.choice([-0.12, 0.1, 0.125], len(beats)), 0.0)
    return np.round(beats + pull, 3)


def project(**beats):
    p = Project()
    for k, v in beats.items():
        setattr(p.beats, k, v)
    return p


# ------------------------------------------------------------------ the tempo
def test_tempo_is_fitted_over_the_whole_song_not_the_median_interval():
    # The spectral tracker's intervals come in whole analysis frames: 0.488 or 0.511 s for a 0.5 s beat, so
    # the median says 117.5 BPM. Over a minute that drifts by over a second; the fit doesn't.
    beats = 1.0 + np.cumsum(np.tile([0.5108, 0.4838, 0.5108, 0.4838, 0.5108], 24))
    assert np.isclose(60 / np.median(np.diff(beats)), 117.5, atol=0.1)
    assert np.isclose(fitted_period(beats), 0.5, atol=1e-3)


def test_fitted_tempo_ignores_drum_pull():
    assert np.isclose(fitted_period(pulled()), P, atol=2e-3)


def test_too_few_beats_for_a_tempo():
    assert fitted_period(np.array([1.0])) is None


# ------------------------------------------------------------------ the grid
def test_steady_grid_ignores_where_the_hits_fall():
    out = steady_beats(pulled(), [1.0], DUR)
    assert np.allclose(out, TRUE, atol=0.02)
    assert np.allclose(np.diff(out), np.diff(out)[0])  # perfectly even


def test_key_beats_alone_used_to_follow_the_drum():
    # The old behaviour, still the default: shifted detected beats keep the drum's pull.
    p = project(key_beats=[1.0])
    beats, _ = song_beats(p, pulled(), DUR)
    assert np.abs(beats - TRUE[:len(beats)]).max() > 0.1


def test_steady_mode_is_used_by_the_timeline():
    p = project(key_beats=[1.0], grid=STEADY)
    _, sections = resolve_sections(p, pulled(), DUR)
    b = sections[0].beats
    assert np.allclose(b[b >= 1.0 - 1e-6], TRUE, atol=0.02) and np.allclose(b[b < 1.0 - 1e-6], [0.0, 0.5], atol=0.01)


def test_a_set_tempo_wins_over_the_detected_one():
    out = steady_beats(pulled(), [1.0], DUR, bpm=100)
    assert np.allclose(np.diff(out), 0.6) and out[0] == 1.0


def test_two_key_beats_fit_the_spacing_between_them_exactly():
    # 60 beats apart, but the detected tempo is a hair off: the beats stretch so the second key is a beat.
    out = steady_beats(pulled(), [1.0, 31.06], DUR)
    seg = out[(out >= 1.0) & (out <= 31.06)]
    assert len(seg) == 61 and np.isclose(seg[-1], 31.06) and np.allclose(np.diff(seg), 30.06 / 60)


def test_a_key_beat_off_the_grid_restarts_it():
    # Half a beat out (the beat really shifted, e.g. after a break): run steady up to it, then restart there.
    out = steady_beats(pulled(), [1.0, 20.25], DUR)
    before = out[out < 20.25]
    assert np.allclose(np.diff(before), P, atol=2e-3) and 20.25 - before[-1] >= P / 2 - 1e-6
    assert 20.25 in np.round(out, 6) and np.allclose(np.diff(out[out >= 20.25]), P, atol=2e-3)


def test_nothing_before_the_first_key_beat_and_nothing_past_the_end():
    out = steady_beats(pulled(), [3.0], 20.2)
    assert out[0] == 3.0 and out[-1] < 20.2


def test_without_key_beats_the_grid_follows_the_detected_beats_on_average():
    out = steady_beats(pulled(), [], DUR)
    assert np.allclose(out, TRUE[:len(out)], atol=0.06) and len(out) >= len(TRUE) - 1
    assert np.allclose(np.diff(out), np.diff(out)[0])


def test_a_section_tempo_still_wins_inside_its_section():
    p = project(key_beats=[1.0], grid=STEADY)
    p.sections = [SectionSpec("A", 0.0), SectionSpec("B", 20.0, bpm=100, first_beat=20.0)]
    _, sections = resolve_sections(p, pulled(), DUR)
    assert np.allclose(np.diff(sections[1].beats), 0.6)


# ------------------------------------------------------------------ real audio
def syncopated_song(sr=22050, dur=30.0):
    """A heavy 55 Hz kick on the "and" of every beat; the beat itself is a faint hi-hat, silent every third
    beat. The spectral detector locks onto the kicks, half a beat off the real beat."""
    y = np.zeros(int(sr * dur))
    rng = np.random.default_rng(0)

    def hit(at, sig, decay):
        i, n = int(at * sr), int(0.25 * sr)
        seg = sig[:n] * np.exp(-decay * np.arange(n) / sr)
        j = min(len(y), i + n)
        y[i:j] += seg[:j - i]

    tt = np.arange(int(0.25 * sr)) / sr
    for k, beat in enumerate(np.arange(1.0, dur - 0.5, P)):
        hit(beat + P / 2, 0.9 * np.sin(2 * np.pi * 55 * tt), 25)
        if k % 3:
            hit(beat, 0.002 * rng.standard_normal(len(tt)), 60)
    return y.astype(np.float32), sr


def test_on_a_syncopated_song_the_steady_grid_lands_on_the_real_beat():
    y, sr = syncopated_song()
    detected = np.asarray(SpectralBeatDetector().detect(y, sr))
    true = np.arange(1.0, 29.5, P)
    off = np.abs(((detected - 1.0) / P + 0.5) % 1 - 0.5)
    assert np.median(off) > 0.3  # the detector picked the kicks, half a beat off
    p = project(key_beats=[1.0], grid=STEADY)
    beats, _ = song_beats(p, detected, 30.0)
    assert np.allclose(beats[:len(true)], true, atol=0.015)


# ------------------------------------------------------------------ project file, undo, CLI
def test_grid_and_tempo_round_trip_through_the_project_file():
    p = project(grid=STEADY, bpm=112.5, key_beats=[1.0])
    d = project_to_dict(p)
    assert d["beats"]["grid"] == "steady" and d["beats"]["bpm"] == 112.5
    import tomli_w
    back = parse_project(tomli_w.dumps(d))
    assert back.beats.grid == STEADY and back.beats.bpm == 112.5


def test_default_grid_is_not_written():
    assert "grid" not in project_to_dict(Project()).get("beats", {})


def test_unknown_grid_is_a_problem():
    from ezmvm.choreography.rules import problems
    assert any("grid" in msg for msg in problems(project(grid="wobbly")))


def test_undo_covers_the_grid_and_song_tempo():
    p, h = project(), edit.History()
    h.record(p)
    p.beats.grid, p.beats.bpm = STEADY, 110.0
    assert h.undo(p) and p.beats.grid == "detected" and p.beats.bpm is None


def test_cli_sets_the_steady_grid(tmp_path, media):
    f = tmp_path / "p.toml"
    f.write_text(f'[audio]\npath = "{(media / "song.wav").as_posix()}"\n')
    run = [sys.executable, "-m", "ezmvm", "keybeats", str(f)]
    subprocess.run([*run, "--steady", "--bpm", "112.5", "--add", "1.0"], check=True, capture_output=True)
    back = parse_project(f.read_text())
    assert back.beats.grid == STEADY and back.beats.bpm == 112.5 and back.beats.key_beats == [1.0]
    out = subprocess.run([*run, "--detected", "--bpm", "0"], check=True, capture_output=True, text=True).stdout
    back = parse_project(f.read_text())
    assert back.beats.grid == "detected" and back.beats.bpm is None and "detected" in out.lower()


# ------------------------------------------------------------------ tap tempo
def test_a_tapped_tempo_close_to_the_detected_one_takes_the_precise_one():
    # Tapping is good to a BPM or so; over a long section that drifts. The detected beats know it to 0.01.
    assert edit.refine_tapped_tempo(119.1, pulled()) == round(60 / fitted_period(pulled()), 3)
    assert abs(edit.refine_tapped_tempo(119.1, pulled()) - 120) < 0.2


def test_a_tapped_tempo_the_detector_disagrees_with_is_kept():
    assert edit.refine_tapped_tempo(90.0, pulled()) == 90.0  # e.g. the detector found double time
    assert edit.refine_tapped_tempo(119.0, np.array([1.0])) == 119.0


def test_the_tempo_is_refined_from_the_beats_inside_the_tapped_section():
    beats = np.concatenate([np.arange(0, 20, 0.6), np.arange(20, 40, 0.5)])  # 100 BPM, then 120 BPM
    assert abs(edit.refine_tapped_tempo(118.0, beats, 20.0, 40.0) - 120) < 0.01

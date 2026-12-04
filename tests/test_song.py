"""Song analysis: one service the renderer, CLI and GUI share."""

import numpy as np
import pytest

from ezmvm.choreography import Project
from ezmvm.plugins import BeatDetector, default_registry
from ezmvm.song import SongAnalysis, analyse_samples, analyse_song, detect_beats, song_key


class Fixed(BeatDetector):
    """Returns whatever it was given, out of order and out of range, to show the clean-up."""

    def __init__(self, beats):
        self.beats = beats

    def detect(self, samples, sr):
        return self.beats


def test_beats_are_sorted_and_kept_inside_the_window():
    a = analyse_samples(np.zeros(22050 * 4), 22050, 4.0, Fixed([3.0, -0.1, 1.0, 4.5, 2.0]))
    assert a.beats.tolist() == [1.0, 2.0, 3.0]
    assert a.duration == 4.0


def test_peaks_are_the_loudest_sample_per_hundredth_of_a_second():
    sr = 1000
    samples = np.zeros(sr)
    samples[15], samples[500] = -0.75, 0.5
    a = analyse_samples(samples, sr, 1.0, Fixed([]))
    assert a.sr_peaks == 100 and len(a.peaks) == 100
    assert a.peaks[1] == 0.75 and a.peaks[50] == 0.5 and a.peaks[0] == 0


def test_bpm_is_the_median_tempo_or_none():
    assert SongAnalysis(np.arange(0, 8, 0.5), 8.0, np.zeros(1)).bpm == pytest.approx(120)
    assert SongAnalysis(np.array([1.0]), 8.0, np.zeros(1)).bpm is None


def test_song_key_changes_with_what_the_analysis_depends_on(media):
    p = Project(base_dir=media)
    assert song_key(p) is None  # no song chosen
    p.audio.path = "missing.wav"
    assert song_key(p) is None
    p.audio.path = "song.wav"
    k = song_key(p)
    p.beats.options = {"sensitivity": 2}
    assert song_key(p) != k
    p.beats.options = {}
    assert song_key(p) == k
    p.audio.start = 1.0
    assert song_key(p) != k


def test_analyse_song_finds_the_test_kick(media):
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    a = analyse_song(p, default_registry())
    assert a.duration == pytest.approx(8.0, abs=0.05)
    assert a.bpm == pytest.approx(120, rel=0.05)
    assert a.key == song_key(p)
    beats, duration = detect_beats(p)  # the old two-value form agrees
    assert np.array_equal(beats, a.beats) and duration == a.duration

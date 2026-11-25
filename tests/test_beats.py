import numpy as np
import pytest

from ezmvm.builtin.beats import FixedTempoDetector, SpectralBeatDetector

SR = 22050


def click_track(bpm, seconds=20, first=0.3):
    y = np.zeros(int(SR * seconds), dtype=np.float32)
    t = np.arange(int(0.05 * SR)) / SR
    click = (np.sin(2 * np.pi * 80 * t) * np.exp(-60 * t)).astype(np.float32)
    for b in np.arange(first, seconds - 0.1, 60 / bpm):
        i = int(b * SR)
        y[i:i + len(click)] += click[: len(y) - i]
    return y


@pytest.mark.parametrize("bpm", [90, 120, 140])
def test_spectral_detector_finds_tempo_and_phase(bpm):
    beats = SpectralBeatDetector().detect(click_track(bpm), SR)
    period = 60 / bpm
    assert abs(np.median(np.diff(beats)) - period) < 0.02
    # Every detected beat sits within 40 ms of a real click.
    phase = (beats - 0.3) / period
    assert np.max(np.abs(phase - np.round(phase))) * period < 0.04


def test_fixed_detector():
    beats = FixedTempoDetector(bpm=60, first_beat=0.5).detect(np.zeros(SR * 3, np.float32), SR)
    assert list(beats) == [0.5, 1.5, 2.5]

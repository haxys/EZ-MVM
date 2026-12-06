"""The song's beats as the timeline uses them: detected and lined up to the key beats, or a steady grid.

`[beats] grid` picks how:

- "detected" (the default): the detector's beats, each stretch shifted so it lands on its key beat (see
  key_beats.py), with beats lost in quiet spots put back (see missed_beats.py). The beats follow the music,
  so they follow a song that speeds up or drifts, but also a syncopated drum that pulls them off the beat.
- "steady": evenly spaced beats, laid out from each key beat at the song's tempo, ignoring where the
  detector's beats fall. For songs where the real beat is quiet or silent (a cymbal under a syncopated kick).
  The tempo is `[beats] bpm` if set, else fitted through all the detected beats (see grid.fitted_period).
  Between two key beats the spacing is fitted so both land on a beat, as long as they are (nearly) a whole
  number of beats apart; if not (the beat really shifted) the grid runs on at the tempo and restarts on the
  later key beat. With no key beats the grid follows the detected beats on average.

A section's own BPM (tap tempo) still lays its own grid inside that section (see sections.section_grid).
"""

from __future__ import annotations

import numpy as np

from ..choreography import Project
from ..grid import GRID_DETECTED, GRID_STEADY, GRIDS, beat_numbers, fitted_period
from .key_beats import anchor_beats, resolve_keys
from .missed_beats import fill_missed_beats

DETECTED, STEADY = GRID_DETECTED, GRID_STEADY
__all__ = ["DETECTED", "GRIDS", "STEADY", "song_beats", "song_tempo", "steady_beats"]
FIT = 0.25  # beats: two key beats this close to a whole number of beats apart are fitted exactly


def song_beats(project: Project, detected: np.ndarray, duration: float) -> tuple[np.ndarray, list[float]]:
    """The beats the timeline is built on, and the key beats (resolved: see key_beats.resolve_keys)."""
    keys = resolve_keys(project, detected)
    if project.beats.grid == STEADY:
        return steady_beats(detected, keys, duration, project.beats.bpm), keys
    return fill_missed_beats(anchor_beats(detected, keys, duration)), keys


def song_tempo(project: Project, detected: np.ndarray) -> float | None:
    """The tempo (BPM) a steady grid runs at: the one set, or the one fitted through the detected beats."""
    if project.beats.bpm:
        return float(project.beats.bpm)
    period = fitted_period(detected)
    return 60.0 / period if period else None


def steady_beats(detected: np.ndarray, keys: list[float], duration: float,
                 bpm: float | None = None) -> np.ndarray:
    """Evenly spaced beats from each key beat (see the module doc). Falls back to the detected beats lined up
    to the key beats when there is no tempo to go on (fewer than two beats detected and no `bpm`)."""
    b = np.sort(np.asarray(detected, dtype=float))
    period = 60.0 / bpm if bpm else fitted_period(b)
    if not period or period <= 0:
        return anchor_beats(b, keys, duration)
    if not keys:
        counted = beat_numbers(b)
        if counted is None:
            return b
        n, _ = counted
        phase = b[0] + float(np.median(b - b[0] - n * period))  # the line through them, robust to pulled beats
        keys = [phase + period * np.ceil((b[0] - period / 2 - phase) / period)]
    out: list[np.ndarray] = []
    for i, k in enumerate(keys):
        nxt = keys[i + 1] if i + 1 < len(keys) else None
        if nxt is None:
            count = int(np.floor((duration - k) / period - 1e-9)) + 1
            out.append(k + period * np.arange(max(1, count)))
            continue
        gap = nxt - k
        whole = round(gap / period)
        if whole >= 1 and abs(gap / period - whole) <= FIT:
            out.append(k + gap * np.arange(whole) / whole)
        else:  # off the grid: steady up to half a beat before the next key beat
            count = int(np.floor((gap - period / 2) / period + 1e-9)) + 1
            out.append(k + period * np.arange(max(1, count)))
    beats = np.concatenate(out)
    return beats[beats < duration - 1e-9]

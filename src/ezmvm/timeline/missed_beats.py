"""Missed beats: beats the detector lost where the music went quiet, put back.

Bars are counted beat by beat, so a single missed beat moves every later downbeat a beat late. Where the
tempo is well established on both sides, a gap between two detected beats that is (nearly) a whole number of
beats long gets the missing beats back, evenly spaced between the two, so they stay locked to the beats that
are really there. That holds for a whole silent bar or two as well.

Left alone: a gap that isn't close to a whole number of beats (the beat really shifted), a gap where the tempo
before and after differs (a tempo change), and anything before the first or after the last beat. Key beats
fix those (see key_beats.py). Detected beats are never moved or removed.
"""

from __future__ import annotations

import numpy as np

NEIGHBOURS = 8        # intervals each side that set the local tempo
TOLERANCE = 0.15      # beats: how far off a whole number of beats a gap may be
SAME_TEMPO = 0.08     # the tempo either side of a gap may differ by this fraction
MAX_FILL = 32         # beats: longer gaps are breaks, not missed beats


def fill_missed_beats(beats: np.ndarray) -> np.ndarray:
    """`beats` (sorted times) with the beats missing from gaps of a whole number of beats added."""
    b = np.sort(np.asarray(beats, dtype=float))
    if len(b) < 4:
        return b
    d = np.diff(b)
    added: list[np.ndarray] = []
    for i, gap in enumerate(d):
        before, after = d[max(0, i - NEIGHBOURS):i], d[i + 1:i + 1 + NEIGHBOURS]
        sides = [float(np.median(s)) for s in (before, after) if len(s) >= 2]
        if not sides:
            continue
        if len(sides) == 2 and abs(sides[0] - sides[1]) > SAME_TEMPO * min(sides):
            continue  # the tempo changes here
        period = float(np.mean(sides))
        n = round(gap / period)
        if 2 <= n <= MAX_FILL and abs(gap / period - n) <= TOLERANCE:
            added.append(b[i] + gap * np.arange(1, n) / n)
    return np.sort(np.concatenate([b, *added])) if added else b

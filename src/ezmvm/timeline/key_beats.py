"""Key beats: points where a beat is known to land, which the song's beat grid is lined up to.

Beat detectors are sometimes a little early or late, count a noise in the intro as a beat, or lose the beat
where a dynamic song pauses or shifts. A key beat fixes that stretch with one point: the detected beats from
it up to the next key beat all move by the same amount, so that one lands exactly on it (the tempo the
detector found is kept). The first key beat is the song's first beat: beats before it are ignored and bar 1
starts there (the lead-up before it is projected back from it, as a guide only: see
sections.project_lead_up). Every key beat also forces a cut, and auto-fill counts its phrases again from it.

Key beats come from `[beats] key_beats` (seconds from the start of the audio window). A Lead-in section (the
song's first section, called "Lead-in") ends on the first beat, so its end is a key beat too, unless one set
by hand comes before it. That one is only as exact as a dragged boundary, though, so it picks the detected
beat the next section starts on (with the bar grid's elasticity: a boundary a hair after the drop still
starts on the drop) instead of moving the beats. With no key beats the detected beats are used as found.
"""

from __future__ import annotations

import numpy as np

from ..choreography import LEAD_IN, Project, SectionSpec
from ..grid import BEAT_TOLERANCE, LATE_START

_LEAD_IN_KEY = LEAD_IN.lower().replace("-", "")
SAME = 0.05  # seconds: two key beats this close are the same one


def is_lead_in(spec: SectionSpec) -> bool:
    """Whether a section is called Lead-in ("lead in", "LEADIN"... count too)."""
    return spec.name.strip().lower().replace("-", "").replace(" ", "") == _LEAD_IN_KEY


def lead_in_end(project: Project) -> float | None:
    """Where the Lead-in section ends (the next section's start), or None if the song has no lead-in."""
    s = project.sections
    if len(s) >= 2 and is_lead_in(s[0]):
        return float(s[1].start)
    return None


def key_beats(project: Project) -> list[float]:
    """The project's key beats in order: those set by hand, plus the end of a Lead-in section when no key
    beat set by hand comes before it."""
    keys = sorted({round(max(0.0, float(k)), 3) for k in project.beats.key_beats})
    end = lead_in_end(project)
    if end is not None and not (keys and keys[0] <= end + SAME):
        keys.insert(0, end)
    return keys


def resolve_keys(project: Project, detected: np.ndarray) -> list[float]:
    """The key beats as the timeline uses them: a lead-in's end replaced by the detected beat it starts on."""
    keys = key_beats(project)
    end = lead_in_end(project)
    if keys and end is not None and keys[0] == end and end not in project.beats.key_beats:
        keys[0] = starting_beat(end, np.sort(np.asarray(detected, dtype=float)))
    return keys


def starting_beat(t: float, beats: np.ndarray) -> float:
    """The detected beat a section starting at `t` starts on: one within BEAT_TOLERANCE of it, or the one
    before it when the section opens with nearly a full beat of silence (see sections._start_beat), else the
    first one after it. `t` itself when there are none."""
    if not len(beats):
        return t
    near = beats[np.abs(beats - t) <= BEAT_TOLERANCE]
    if len(near):
        return float(near[0])
    after, before = beats[beats > t], beats[beats < t]
    if not len(after):
        return t
    period = float(np.median(np.diff(beats))) if len(beats) > 1 else np.inf
    if len(before) and period * (1 - LATE_START) <= after[0] - t <= period + BEAT_TOLERANCE:
        return float(before[-1])
    return float(after[0])


def first_beat(project: Project) -> float | None:
    """Where beat 1 of bar 1 is pinned, or None when it is simply the first beat detected."""
    keys = key_beats(project)
    return keys[0] if keys else None


def anchor_beats(detected: np.ndarray, keys: list[float], duration: float | None = None) -> np.ndarray:
    """The detected beats lined up to the key beats.

    Before the first key beat: nothing. From each key beat to the next, the detected beats move together so
    that the one nearest the key beat (within half a beat) lands on it; with none that close (silence) the
    key beat is added as a beat. Beats within half a beat before the next key beat give way to it, and beats
    pushed past `duration` are dropped.
    """
    b = np.sort(np.asarray(detected, dtype=float))
    if not keys:
        return b
    half = float(np.median(np.diff(b))) / 2 if len(b) > 1 else np.inf
    out: list[np.ndarray] = []
    for i, k in enumerate(keys):
        nxt = keys[i + 1] if i + 1 < len(keys) else np.inf
        seg = b[(b >= k - half) & (b < nxt)] if np.isfinite(half) else b[b < nxt]
        if len(seg):
            j = int(np.argmin(np.abs(seg - k)))
            if abs(seg[j] - k) <= half:
                seg = seg + (k - seg[j])
        limit = nxt - half if np.isfinite(half) else nxt
        seg = seg[(seg > k + 1e-6) & (seg < limit - 1e-6)]
        out += [np.array([k]), seg]
    beats = np.concatenate(out)
    return beats[beats < duration] if duration is not None else beats

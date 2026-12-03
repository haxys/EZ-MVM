"""Visual beats: line up the moments of impact in a clip with the music's beats.

Each clip can carry `beats`: times (seconds into the file) of a footstep, a punch, a slam... marked by
hand in the app or suggested by a VisualBeatDetector plugin. When a slot shows such a clip, the timeline
moves the clip's in-point, and if that lands one more beat, nudges its speed by a few percent, so the
marked moments fall on the music's beats while the shot is on screen.

Everything here is Qt-free and FFmpeg-free apart from `analyse_clip`, which decodes frames for a detector.
"""

from __future__ import annotations

import functools
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from .config import ClipSyncSettings, Project
from .plugins import Registry, VisualBeatDetector, default_registry


@dataclass(frozen=True)
class Alignment:
    start: float          # in-point in the clip (seconds into the file)
    rate: float = 1.0     # playback speed: 1.05 plays 5% faster
    hits: int = 0         # visual beats that land on a music beat while the shot is on screen
    half_hits: int = 0    # ... that land halfway between two beats
    misses: int = 0       # ... that are on screen but land off the beat
    strong_hits: int = 0  # ... of the hits, how many land on a major beat (the first beat of a bar)
    score: float = 0.0


STRONG_BONUS = 0.75  # extra credit for an impact on a major beat: worth more than an extra half-beat hit


def _score(visual: np.ndarray, full: np.ndarray, half: np.ndarray, start: float, rate: float,
           window: float, tol: float, strong: np.ndarray | None = None) -> tuple[float, int, int, int, int]:
    t = (visual - start) / rate                     # output time (from the shot's first frame) of each beat
    t = t[(t >= -tol) & (t < window - tol)]         # only beats that are on screen count
    if not len(t):
        return 0.0, 0, 0, 0, 0
    d_full = np.min(np.abs(t[:, None] - full[None, :]), axis=1) if len(full) else np.full(len(t), np.inf)
    d_half = np.min(np.abs(t[:, None] - half[None, :]), axis=1) if len(half) else np.full(len(t), np.inf)
    hit = d_full <= tol
    half_hit = ~hit & (d_half <= tol)
    miss = ~hit & ~half_hit
    hits, halves, misses = int(hit.sum()), int(half_hit.sum()), int(miss.sum())
    strongs = 0
    if strong is not None and len(strong):
        strongs = int((hit & (np.min(np.abs(t[:, None] - strong[None, :]), axis=1) <= tol)).sum())
    # An on-screen impact that lands off the beat is what looks wrong, so it costs half a hit.
    score = hits + STRONG_BONUS * strongs + 0.5 * halves - 0.5 * misses - 2.0 * abs(rate - 1.0)
    return score, hits, halves, misses, strongs


def align(visual: Sequence[float], music: Sequence[float], length: float, lo: float, hi: float,
          hint: float, window: float | None = None, max_speed: float = 0.1, tolerance: float = 0.06,
          half_beats: bool = True, max_shift: float | None = None,
          avoid: Sequence[float] = (), strong: Sequence[float] = ()) -> Alignment:
    """Best in-point (and speed) for a clip so its visual beats land on the music's beats.

    visual:  the clip's visual beats, in seconds into the file.
    music:   music beat times relative to the shot's first frame.
    length:  seconds of output the shot's footage covers (including its outgoing transition).
    window:  seconds the shot is on screen on its own (default `length`); beats after it don't count.
    lo, hi:  the usable part of the clip (its trim).
    hint:    the in-point to keep when nothing scores better (the sequencer's pick or the user's).
    max_shift: how far (seconds) the in-point may move from `hint`. Without a limit every shot that uses
             a long clip would jump to the same best-scoring moment; the limit keeps the variety the
             sequencer (or the user) chose.
    strong:  the major beats (first beat of each bar) among `music`, same timing. A hit there scores more,
             so a clip with one marked beat lands it on a major beat whenever one is in reach.
    avoid:   in-points already used for this clip; landing within half a shot of one costs one and a half hits,
             so two shots don't show the same moment unless it's clearly the only good one.

    Speed changes need two marked beats: a clip with only one is never retimed, only moved. With two
    or more, speed changes only when that lands more beats than normal speed can, and never by more
    than `max_speed` (0.1 = 90%..110%).
    """
    if len(visual) < 2:
        max_speed = 0.0
    window = length if window is None else window
    v = np.sort(np.asarray([b for b in visual if lo - tolerance <= b <= hi + tolerance], dtype=float))
    full = np.sort(np.asarray([m for m in music if -tolerance <= m < window], dtype=float))
    half = (full[:-1] + full[1:]) / 2 if half_beats and len(full) > 1 else np.array([])
    strong_arr = np.sort(np.asarray([m for m in strong if -tolerance <= m < window], dtype=float))
    def reused(a: float) -> float:
        return 1.5 if any(abs(a - u) < 0.5 * length for u in avoid) else 0.0

    base = _score(v, full, half, hint, 1.0, window, tolerance, strong_arr)
    best = Alignment(hint, 1.0, base[1], base[2], base[3], base[4], base[0] - reused(hint))
    if not len(v) or not len(full):
        return best

    # Candidates: normal speed with any visual beat on any music beat, plus, for each pair of visual
    # beats, the speed (within limits) that puts both on a pair of music beats.
    cands: set[tuple[float, float]] = {(round(float(vi - m), 4), 1.0) for vi in v for m in full}
    if max_speed > 0 and len(v) > 1 and len(full) > 1:
        for i in range(len(v)):
            for i2 in range(i + 1, len(v)):
                gap = v[i2] - v[i]
                if gap > length * (1 + max_speed):
                    break
                for j in range(len(full)):
                    for j2 in range(j + 1, len(full)):
                        r = gap / (full[j2] - full[j])
                        if abs(r - 1.0) <= max_speed and abs(r - 1.0) > 1e-3:
                            cands.add((round(float(v[i] - r * full[j]), 4), round(float(r), 4)))

    def key(a: Alignment) -> tuple:
        return (round(a.score, 6), -abs(a.rate - 1.0), -abs(a.start - hint))

    for a, r in sorted(cands):
        top = max(lo, hi - r * length)  # a clip shorter than the shot can only start at its trim
        if a < lo - 1e-6 or a > top + 1e-6:
            continue
        if max_shift is not None and abs(a - hint) > max_shift + 1e-6:
            continue
        a = min(max(a, lo), top)
        sc, h, hh, mi, st = _score(v, full, half, a, r, window, tolerance, strong_arr)
        sc -= reused(a)
        cand = Alignment(round(a, 3), r, h, hh, mi, st, sc)
        if key(cand) > key(best):
            best = cand
    return best


# ----------------------------------------------------------------------------- timeline integration
def clip_beats(project: Project) -> dict[str, tuple[list[float], float, float | None]]:
    """Resolved clip path -> (visual beats, trim start, trim end) for every clip that has beats."""
    out = {}
    for c in project.clips:
        if c.beats:
            out[str(project.resolve(c.path))] = (sorted(c.beats), c.start, c.end)
    return out


def sync_timeline(project: Project, tl, settings: ClipSyncSettings | None = None) -> int:
    """Move in-points (and speeds) of every slot whose clip has visual beats. Returns slots changed."""
    from .media import probe

    settings = settings or project.clip_sync
    if not settings.enabled:
        return 0
    table = clip_beats(project)
    if not table:
        return 0
    changed = 0
    used: dict[str, list[float]] = {}
    for k, shot in enumerate(tl.shots):
        incoming = tl.shots[k - 1].transition_duration if k > 0 else 0.0
        music = np.asarray(tl.sections[shot.section].beats, dtype=float)
        rel = music - shot.start
        # Major beats: the first beat of each bar, counting bars from the section's first beat.
        bpb = settings.beats_per_bar
        strong = music[::bpb] - shot.start if bpb and bpb > 0 else np.array([])
        # A major beat hidden under the incoming transition (e.g. the cut itself, mid-fade) doesn't count.
        strong = strong[strong >= incoming - settings.tolerance] if incoming > 0 else strong
        for slot in shot.slots:
            if slot.clip is None or not slot.sync:
                continue
            entry = table.get(str(slot.clip))
            if entry is None:
                continue
            beats, lo, hi = entry
            if hi is None:
                try:
                    hi = probe(slot.clip).duration
                except Exception:
                    hi = None
            hi = hi if hi is not None else max(beats) + shot.length
            res = align(beats, rel, shot.length, lo, hi, hint=slot.start, window=shot.end - shot.start,
                        max_speed=settings.max_speed, tolerance=settings.tolerance,
                        half_beats=settings.half_beats, max_shift=settings.max_shift,
                        avoid=used.get(str(slot.clip), ()), strong=strong)
            used.setdefault(str(slot.clip), []).append(res.start)
            if res.start != slot.start or res.rate != 1.0:
                changed += 1
            slot.start, slot.rate, slot.beat_hits = res.start, res.rate, res.hits
    return changed


# ----------------------------------------------------------------------------- analysis (suggest / snap)
@dataclass(frozen=True)
class MotionCurve:
    times: np.ndarray
    strength: np.ndarray

    def snap(self, t: float, before: float = 0.25, after: float = 0.08) -> float:
        """Move a hand-tapped time to the strongest moment just before it (or very slightly after).

        Taps made while watching come late (reaction time), so the window looks back further than ahead.
        If nothing stands out there, the tap is kept as it is.
        """
        if not len(self.times):
            return t
        sel = (self.times >= t - before) & (self.times <= t + after)
        if not sel.any():
            return t
        idx = np.flatnonzero(sel)
        k = idx[np.argmax(self.strength[idx])]
        strong = float(np.percentile(self.strength, 90)) if len(self.strength) > 10 else 0.0
        if self.strength[k] <= max(strong, 1e-6):
            return t
        return round(float(self.times[k]), 3)


def analyse_clip(path: str | Path, detector: VisualBeatDetector | None = None,
                 cancel: threading.Event | None = None,
                 on_progress: Callable[[float], None] | None = None) -> tuple[MotionCurve, list[float]]:
    """Decode a clip and run a visual beat detector on it. Returns (strength curve, suggested beats)."""
    from .media import probe
    from .scenes import analysis_frames

    detector = detector or make_detector()
    duration = probe(path).duration

    def on_time(t: float) -> None:
        if on_progress and duration:
            on_progress(max(0.0, min(1.0, t / duration)))

    times, strength = detector.analyse(analysis_frames(path, detector.analysis_size, cancel, on_time))
    times, strength = np.asarray(times, float), np.asarray(strength, float)
    return MotionCurve(times, strength), detector.pick(times, strength)


@functools.lru_cache(maxsize=64)
def _cached(path: str, mtime: float, name: str) -> tuple[MotionCurve, list[float]]:
    return analyse_clip(path, make_detector(name))


def analyse_clip_cached(path: str | Path, name: str = "motion") -> tuple[MotionCurve, list[float]]:
    p = Path(path)
    return _cached(str(p.resolve()), p.stat().st_mtime, name)


def make_detector(name: str = "motion", registry: Registry | None = None, **options) -> VisualBeatDetector:
    det = (registry or default_registry()).create("visual_beat_detectors", name, **options)
    assert isinstance(det, VisualBeatDetector)
    return det


def merge_beats(existing: Sequence[float], new: Sequence[float], min_gap: float = 0.1) -> list[float]:
    """Add `new` beats to `existing`, skipping any within `min_gap` of one already there."""
    out = sorted(existing)
    for b in sorted(new):
        if all(abs(b - e) >= min_gap for e in out):
            out.append(round(float(b), 3))
    return sorted(out)

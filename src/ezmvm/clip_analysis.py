"""Suggesting visual beats: decode a clip's frames and run a visual beat detector on them.

This is the FFmpeg side of clip sync (ezmvm/clipsync.py lines the marked beats up with the music).
"""

from __future__ import annotations

import functools
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .plugins import Registry, VisualBeatDetector, default_registry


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

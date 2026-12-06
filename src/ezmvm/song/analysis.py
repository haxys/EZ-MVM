"""Song analysis: the beats and loudness of the project's audio window, computed in one place.

The renderer, the CLI and the GUI all ask this module, so they always agree on where the beats are.
`analyse_samples` is pure (samples in, analysis out); `analyse_song` adds the decoding.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..choreography import Project
from ..grid import fitted_period, parse_meter
from ..media import decode_audio, probe
from ..plugins import BeatDetector, Registry, default_registry
from .sections import SectionOptions, SuggestedSection, suggest_sections

ANALYSIS_SR = 22050
PEAKS_PER_SECOND = 100


@dataclass
class SongAnalysis:
    """Beat times relative to the audio window's start, the window's length, and its loudness envelope."""

    beats: np.ndarray
    duration: float
    peaks: np.ndarray  # max |amplitude| per 1/PEAKS_PER_SECOND s
    key: tuple = ()  # what the analysis was computed from (see song_key)
    sr_peaks: int = PEAKS_PER_SECOND

    @property
    def bpm(self) -> float | None:
        """The song's tempo fitted through all its beats (see grid.fitted_period), or None with fewer than two."""
        period = fitted_period(self.beats)
        return 60 / period if period else None


def audio_window(project: Project) -> tuple[Path, float, float]:
    """The song file, and the start and length (seconds) of the part the video uses."""
    path = project.resolve(project.audio.path)
    info = probe(path)
    if not info.has_audio or not info.duration:
        raise ValueError(f"{project.audio.path} has no readable audio")
    start = max(0.0, project.audio.start)
    end = min(project.audio.end or info.duration, info.duration)
    if end - start <= 1.0:
        raise ValueError("The audio window is shorter than one second")
    return path, start, end - start


def song_key(project: Project) -> tuple | None:
    """Everything an analysis depends on, or None when there is no song file yet. Equal keys, equal analyses."""
    if not project.audio.path:
        return None
    path = project.resolve(project.audio.path)
    if not path.exists():
        return None
    return (str(path), project.audio.start, project.audio.end, project.beats.detector,
            repr(sorted(project.beats.options.items())))


def make_beat_detector(project: Project, registry: Registry) -> BeatDetector:
    detector = registry.create("beat_detectors", project.beats.detector, **project.beats.options)
    assert isinstance(detector, BeatDetector)
    return detector


def analyse_samples(samples: np.ndarray, sr: int, duration: float, detector: BeatDetector,
                    key: tuple = ()) -> SongAnalysis:
    """Detect beats (kept inside 0..duration, sorted) and the loudness envelope of mono `samples`."""
    beats = np.asarray(detector.detect(samples, sr), dtype=float)
    beats = np.sort(beats[(beats >= 0) & (beats <= duration)])
    hop = sr // PEAKS_PER_SECOND
    n = len(samples) // hop
    peaks = np.abs(samples[: n * hop]).reshape(n, hop).max(axis=1) if n else np.zeros(1)
    return SongAnalysis(beats, duration, peaks, key)


def analyse_song(project: Project, registry: Registry | None = None) -> SongAnalysis:
    """Decode the project's audio window and analyse it."""
    registry = registry or default_registry()
    path, start, duration = audio_window(project)
    samples = decode_audio(path, ANALYSIS_SR, start, duration)
    return analyse_samples(samples, ANALYSIS_SR, duration, make_beat_detector(project, registry),
                           song_key(project) or ())


def detect_beats(project: Project, registry: Registry | None = None) -> tuple[np.ndarray, float]:
    """Beat times relative to the audio window's start, and the window's duration."""
    a = analyse_song(project, registry)
    return a.beats, a.duration


def suggest_song_sections(project: Project, registry: Registry | None = None,
                          options: SectionOptions | None = None) -> list[SuggestedSection]:
    """Suggested sections for the project's audio window, on its detected beats and time signature.

    Bars count in the project's [beats] time_signature; sections' own meters are ignored, since the
    suggestions are meant to replace those sections.
    """
    registry = registry or default_registry()
    path, start, duration = audio_window(project)
    samples = decode_audio(path, ANALYSIS_SR, start, duration)
    a = analyse_samples(samples, ANALYSIS_SR, duration, make_beat_detector(project, registry))
    if len(a.beats) < 8:
        raise ValueError("Too few beats were found to suggest sections")
    bpb = parse_meter(project.beats.time_signature).beats_per_bar
    return suggest_sections(samples, ANALYSIS_SR, a.beats, bpb, options)

"""Plugin interfaces. Every extension point in EZ-MVM is one of these base classes.

A plugin is a class with a unique `name`. It is constructed with its options (a dict from the
project file) and must not touch FFmpeg directly: it only returns data or filtergraph snippets,
so the core can schedule, combine and test them freely.
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Iterable, Sequence

import numpy as np


class Plugin(ABC):
    name: ClassVar[str]
    description: ClassVar[str] = ""

    def __init__(self, **options: Any) -> None:
        self.options = options


# --------------------------------------------------------------------------- transitions
@dataclass(frozen=True)
class TransitionContext:
    """What a layout-aware transition knows about the cut it bridges."""

    width: int
    height: int
    fps: int
    from_layout: str
    to_layout: str
    from_panels: tuple["Panel", ...]
    to_panels: tuple["Panel", ...]

    def columns(self) -> tuple[int, int]:
        """(side, centre) column widths: from a three-column layout on either side, else thirds."""
        for panels in (self.from_panels, self.to_panels):
            if len(panels) == 3 and len({p.h for p in panels}) == 1 and all(p.y == 0 for p in panels):
                ordered = sorted(panels, key=lambda p: p.x)
                return ordered[0].w, ordered[1].w
        side = (self.width // 3) // 2 * 2
        return side, self.width - 2 * side

    def column_spans(self, panels: Sequence["Panel"]) -> list[tuple[int, int]] | None:
        """(x, width) of each column, left to right, if the panels are full-height columns; else None."""
        if not panels or any(p.y != 0 or p.h != self.height for p in panels):
            return None
        return sorted({(p.x, p.w) for p in panels})

    def split_point(self) -> int:
        """x of the seam of a two-column layout on either side of the cut (old side first), else the middle."""
        for panels in (self.from_panels, self.to_panels):
            spans = self.column_spans(panels)
            if spans and len(spans) == 2:
                return spans[1][0]
        return (self.width // 2) // 2 * 2


class Transition(Plugin):
    """Joins two video streams in an FFmpeg filtergraph.

    `left` is everything rendered so far, `right` is the next shot. The transition starts at
    `offset` seconds into `left` (always on a beat) and lasts `duration` seconds.
    """

    #: False for hard cuts: the planner then gives this transition zero duration.
    uses_duration: ClassVar[bool] = True
    #: True if filter() wants a TransitionContext (layouts and panel geometry) as `ctx`.
    layout_aware: ClassVar[bool] = False

    @abstractmethod
    def filter(self, left: str, right: str, out: str, offset: float, duration: float, **kw) -> str:
        """Return a filtergraph fragment reading [left] and [right] and writing [out].

        Layout-aware transitions receive `ctx: TransitionContext` as a keyword argument.
        """


# --------------------------------------------------------------------------- beat detection
class BeatDetector(Plugin):
    @abstractmethod
    def detect(self, samples: np.ndarray, sr: int) -> np.ndarray:
        """Return beat times in seconds (ascending) for mono float32 `samples` at `sr` Hz."""


# --------------------------------------------------------------------------- sequencing
@dataclass(frozen=True)
class SourceClip:
    path: Path
    start: float
    end: float

    @property
    def length(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class Shot:
    path: Path
    start: float     # seconds into the source clip
    length: float    # seconds of footage to take


class Sequencer(Plugin):
    """Chooses which footage fills each slot between cuts."""

    @abstractmethod
    def plan(self, clips: Sequence[SourceClip], lengths: Sequence[float], rng: random.Random) -> list[Shot]:
        """Return one Shot per entry in `lengths`."""


# --------------------------------------------------------------------------- overlays
@dataclass
class OverlayContext:
    width: int
    height: int
    fps: int
    duration: float
    base_dir: Path
    _inputs: list[list[str]]

    def add_input(self, *args: str) -> int:
        """Add an FFmpeg input (e.g. `"-i", "logo.png"`) and return its stream index."""
        self._inputs.append(list(args))
        return self._input_offset + len(self._inputs) - 1

    def resolve(self, path: str | Path) -> Path:
        p = Path(path).expanduser()
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    _input_offset: int = 0
    animatic: bool = False   # True when rendering a preview: missing files should become placeholders


class Overlay(Plugin):
    """Draws something over the main video (watermark, logo bug, lyrics, ...)."""

    @abstractmethod
    def filter(self, ctx: OverlayContext, inp: str, out: str) -> str:
        """Return a filtergraph fragment reading [inp] and writing [out]."""


# --------------------------------------------------------------------------- layouts
@dataclass(frozen=True)
class Panel:
    """A rectangle of the frame showing one slot's content (optionally mirrored)."""

    x: int
    y: int
    w: int
    h: int
    slot: int
    hflip: bool = False


class Layout(Plugin):
    """Splits the frame into panels. Several panels may show the same slot (e.g. mirrored sides)."""

    #: Human-readable names of the slots, in order. len(slots) is how many sources a shot needs.
    slots: ClassVar[list[str]] = ["main"]

    @abstractmethod
    def panels(self, width: int, height: int) -> list[Panel]:
        """Return the panels for a frame of the given size. Panels must stay inside the frame."""


# --------------------------------------------------------------------------- scene detection
class SceneDetector(Plugin):
    """Finds the hard cuts already present in a video, so it can be split into one clip per scene.

    The core decodes the video and feeds the detector small RGB frames; the detector never runs FFmpeg.
    """

    #: (width, height) the core scales frames to before calling detect(). Small is fast and averages out noise.
    analysis_size: ClassVar[tuple[int, int]] = (128, 72)

    @abstractmethod
    def detect(self, frames: Iterable[tuple[float, np.ndarray]], duration: float | None = None) -> list[float]:
        """Consume (time in seconds, HxWx3 uint8 RGB) pairs in order; return the times where new scenes start.

        0.0 is implied and must not be returned. `duration` is the video's length when known.
        """


# --------------------------------------------------------------------------- visual beats
class VisualBeatDetector(Plugin):
    """Suggests a clip's visual beats: moments of impact (a foot landing, a punch, a sudden stop or flash).

    The core decodes the clip and feeds small RGB frames, as for scene detectors. `analyse` returns a
    per-frame strength curve; the app also uses it to snap hand-tapped beats to the nearest strong frame.
    `pick` turns the curve into beat times; the default keeps clear local peaks at least `min_gap` apart.
    """

    analysis_size: ClassVar[tuple[int, int]] = (96, 54)

    @abstractmethod
    def analyse(self, frames: Iterable[tuple[float, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
        """Consume (time, HxWx3 uint8 RGB) pairs; return (times, strength), one value per frame, strength >= 0."""

    def pick(self, times: np.ndarray, strength: np.ndarray) -> list[float]:
        min_gap = float(self.options.get("min_gap", 0.25))
        sensitivity = float(self.options.get("sensitivity", 1.0))
        return pick_peaks(times, strength, min_gap=min_gap, sensitivity=sensitivity)


def pick_peaks(times: np.ndarray, strength: np.ndarray, min_gap: float = 0.25, sensitivity: float = 1.0,
               window: float = 2.0) -> list[float]:
    """Local maxima that stand out from their surroundings (adaptive threshold), at least `min_gap` apart.

    A peak must beat the median of the strength within +-`window`/2 seconds by 3/sensitivity times the
    median absolute deviation, and reach 15% of the clip's strongest moments.
    """
    times, strength = np.asarray(times, float), np.asarray(strength, float)
    if len(times) < 3 or not np.any(strength > 0):
        return []
    floor = 0.15 * float(np.percentile(strength, 99))
    peaks: list[tuple[float, float]] = []
    for k in range(1, len(times) - 1):
        s = strength[k]
        if s <= floor or s < strength[k - 1] or s < strength[k + 1]:
            continue
        near = strength[np.abs(times - times[k]) <= window / 2]
        med = float(np.median(near))
        mad = float(np.median(np.abs(near - med))) + 1e-9
        if s - med < (3.0 / max(sensitivity, 1e-3)) * mad:
            continue
        peaks.append((float(times[k]), float(s)))
    # Strongest first, then drop anything within min_gap of a stronger peak.
    kept: list[tuple[float, float]] = []
    for t, s in sorted(peaks, key=lambda p: -p[1]):
        if all(abs(t - u) >= min_gap for u, _ in kept):
            kept.append((t, s))
    return sorted(round(t, 3) for t, _ in kept)

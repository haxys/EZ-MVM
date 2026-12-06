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
from typing import TYPE_CHECKING, Any, ClassVar, Iterable, Sequence

import numpy as np

if TYPE_CHECKING:
    from ..export.model import EditList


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
    #: Parts of the new layout's panels whose picture changes at the cut; the rest of the frame carries on
    #: pixel for pixel (a slot `follow`s a clip that stays where it was on screen). None when everything
    #: changes.
    changed: tuple["Panel", ...] | None = None
    #: Parts of the new layout's panels that carry on pixel for pixel (the rest of the frame from `changed`).
    #: A transition must not animate them, or it breaks the continuity of the clip playing there.
    kept: tuple["Panel", ...] = ()

    def unchanged(self, x0: int, x1: int) -> bool:
        """True if the columns x0..x1 show the same clip, at the same place, on both sides of the cut."""
        if self.changed is None:
            return False
        return not any(p.x < x1 and p.x + p.w > x0 for p in self.changed)

    def columns(self) -> tuple[int, int]:
        """(side, centre) column widths: from a three-column layout on either side, else thirds."""
        for panels in (self.from_panels, self.to_panels):
            if len(panels) == 3 and len({p.h for p in panels}) == 1 and all(p.y == 0 for p in panels):
                ordered = sorted(panels, key=lambda p: p.x)
                return ordered[0].w, ordered[1].w
        side = (self.width // 3) // 2 * 2
        return side, self.width - 2 * side

    def column_spans(self, panels: Sequence["Panel"]) -> list[tuple[int, int]] | None:
        """(x, width) of each visible column, left to right, if the panels are full-height columns; else None.

        Later panels are drawn on top, so a full-frame background with a 1/3 inset counts as two columns.
        """
        if not panels or any(p.y != 0 or p.h != self.height for p in panels):
            return None
        return visible_columns(panels, self.width)

    def seam(self, panels: Sequence["Panel"]) -> int | None:
        """x of the seam if the panels form a two-column layout, else None."""
        spans = self.column_spans(panels)
        return spans[1][0] if spans and len(spans) == 2 else None

    def split_point(self) -> int:
        """x of the seam of a two-column layout on either side of the cut (old side first), else the middle."""
        for panels in (self.from_panels, self.to_panels):
            x = self.seam(panels)
            if x is not None:
                return x
        return (self.width // 2) // 2 * 2


def visible_columns(panels: Sequence["Panel"], width: int) -> list[tuple[int, int]]:
    """(x, width) of the visible part of each full-height panel, left to right; later panels are on top."""
    owner = [-1] * width
    for i, p in enumerate(panels):
        for x in range(max(0, p.x), min(width, p.x + p.w)):
            owner[x] = i
    spans: list[tuple[int, int]] = []
    start = 0
    for x in range(1, width + 1):
        if x == width or owner[x] != owner[start]:
            if owner[start] >= 0:
                spans.append((start, x - start))
            start = x
    return spans


@dataclass(frozen=True)
class LayoutChange:
    """A cut where the layout changes, as auto-fill sees it when picking a transition for it."""

    panels_before: int
    panels_after: int
    same_seam: bool = False  # two panels on both sides, split at the same x
    follows: bool = False    # the new shot continues a clip of the old one


class Transition(Plugin):
    """Joins two video streams in an FFmpeg filtergraph.

    `left` is everything rendered so far, `right` is the next shot. The transition starts at
    `offset` seconds into `left` (always on a beat) and lasts `duration` seconds.
    """

    #: False for hard cuts: the planner then gives this transition zero duration.
    uses_duration: ClassVar[bool] = True
    #: True if filter() wants a TransitionContext (layouts and panel geometry) as `ctx`.
    layout_aware: ClassVar[bool] = False
    #: How strongly this transition claims the layout changes `suits` accepts; auto-fill picks the highest
    #: (ties: by name). Built-ins use 1 (fallback), 10 (a specific change) and 100 (continued clips).
    auto_priority: ClassVar[int] = 0
    #: True if the transition leaves continued panels (TransitionContext.kept) alone by itself. Otherwise the
    #: renderer lays the new shot's continued panels back over the transition while it runs, so any
    #: transition only animates the parts of the frame that change.
    keeps_continuity: ClassVar[bool] = False
    #: How many beats this transition lasts when lengths follow the tempo (`[transitions] unit = "beats"`):
    #: about 1 for an all-at-once move, more for one that runs in steps (one beat per step).
    beats: ClassVar[float] = 1.0

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        """True if auto-fill may pick this transition for `change`. A plugin opts in by overriding this."""
        return False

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

    # True: plan() is called once per section (and slot shape) with its own seeded rng, so changes in one
    # section never re-roll the footage of another. False: one call covers the whole video.
    per_section: bool = False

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


# --------------------------------------------------------------------------- effects
@dataclass(frozen=True)
class Param:
    """One option of an effect, described so the app can show a control for it.

    The control is a dropdown when `choices` is set, a checkbox for bool defaults, otherwise a number box
    limited to `lo`..`hi`.
    """

    key: str
    label: str
    default: Any
    choices: tuple = ()
    lo: float | None = None
    hi: float | None = None
    step: float = 0.1
    help: str = ""
    warnings: tuple[tuple[Any, str], ...] = ()  # (value, warning shown when the option has that value)


@dataclass(frozen=True)
class EffectContext:
    """What an effect knows about the shot it is applied to. Times are seconds from the shot's first frame."""

    width: int
    height: int
    fps: int
    length: float                 # seconds of footage the shot renders (including its outgoing transition)
    window: float                 # seconds until the next cut
    beats: tuple[float, ...]      # music beats in [0, length)
    strong: tuple[float, ...] = ()  # the major beats (first of each bar) among `beats`
    incoming: float = 0.0         # length of the incoming transition (the shot is partly hidden until then)
    animatic: bool = False


@dataclass(frozen=True)
class Segment:
    """From output time `at`, footage plays from `src` (seconds into the clip) at `speed` (2.0 = twice as fast)."""

    at: float
    src: float
    speed: float


@dataclass(frozen=True)
class TimeMap:
    """Piecewise-constant playback speed for one slot's clip; the core renders video and clip sound from it."""

    segments: tuple[Segment, ...]  # ascending `at`, the first at 0
    smooth: str = "none"           # slow-motion frames: "none" (repeat), "blend" (cross-fade), "motion" (interpolate)
    landing: float | None = None   # output time of the moment the effect lines up (for display)
    anchors: tuple[float, ...] = ()  # output times where marked visual beats land on music beats (beat warp)

    def source_at(self, t: float) -> float:
        seg = [s for s in self.segments if s.at <= t + 1e-9][-1] if t >= 0 else self.segments[0]
        return seg.src + (t - seg.at) * seg.speed

    @property
    def start(self) -> float:
        return self.segments[0].src

    def span(self, length: float) -> float:
        """Seconds of source footage needed for `length` seconds of output."""
        return self.source_at(length) - self.start


class Effect(Plugin):
    """A per-shot effect. It can retime each clip in the shot, filter the composed shot, or both.

    `retime` returns a TimeMap for one slot's clip (or None to leave it alone); only one retiming effect
    applies per shot. `filter` returns a filtergraph fragment reading [inp] and writing [out], both the
    full frame, after the layout's panels are composed.
    """

    params: ClassVar[tuple[Param, ...]] = ()
    retimes: ClassVar[bool] = False

    def option(self, key: str) -> Any:
        for p in self.params:
            if p.key == key:
                v = self.options.get(key, p.default)
                if p.choices and v not in p.choices:
                    raise ValueError(f"{self.name}: {key} must be one of {', '.join(map(str, p.choices))}")
                if isinstance(p.default, bool):
                    return bool(v)
                if isinstance(p.default, (int, float)) and not isinstance(v, str):
                    v = type(p.default)(v)
                    if (p.lo is not None and v < p.lo) or (p.hi is not None and v > p.hi):
                        raise ValueError(f"{self.name}: {key} must be between {p.lo} and {p.hi}")
                return v
        return self.options.get(key)

    def retime(self, ctx: EffectContext, visual: Sequence[float], lo: float, hi: float,
               hint: float) -> TimeMap | None:
        """Retime a clip. visual: its marked visual beats (seconds into the file); lo..hi: its usable part;
        hint: the in-point chosen so far (by the sequencer, the user or beat sync)."""
        return None

    def filter(self, ctx: EffectContext, inp: str, out: str) -> str | None:
        """A filtergraph fragment from [inp] to [out], or None for no picture change."""
        return None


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


# --------------------------------------------------------------------------- exporters
class Exporter(Plugin):
    """Writes a finished edit to another editor's project format, so a cut can be finished there.

    The core flattens the timeline into an EditList (tracks of cuts, dissolves and markers, on the output's
    frame grid; see ezmvm.export) and hands it over; the exporter only translates it.
    """

    #: File name extension, with the dot (".otio").
    suffix: ClassVar[str] = ""
    #: What the format is called in file dialogs, e.g. "OpenTimelineIO (Kdenlive, DaVinci Resolve)".
    label: ClassVar[str] = ""

    def unavailable(self) -> str | None:
        """Why this exporter can't run here (e.g. a missing library), or None when it can."""
        return None

    @abstractmethod
    def write(self, edit: "EditList", path: Path) -> list[str]:
        """Write `edit` to `path`. Returns what the format (or the editors that read it) can't carry, in plain
        words, on top of `edit.dropped`."""

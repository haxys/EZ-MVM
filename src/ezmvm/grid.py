"""Musical grid: time signatures, bars, and beats divided into halves, thirds and quarters.

Beat trackers find beats, not bars. A time signature says how many of those beats make a bar (so which
of them are downbeats) and how a beat naturally divides. Bars run on across sections in the same time
signature (see ezmvm.timeline.sections.number_bars), so a section boundary never shifts the downbeats.

Simple meters (2/4, 3/4, 4/4, 5/4, 7/8...) count every note of the bottom number as a beat. Compound
meters (6/8, 9/8, 12/8) are felt, and tracked, in dotted-quarter beats of three eighths each: 6/8 has
two beats a bar, each splitting in three.

A `BeatGrid` turns beat times into a continuous beat count, so a length like 2.5 beats or a cut on the
quarter-beat after beat 3 has a time, even where the tempo drifts (positions between two beats are
interpolated linearly).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:  # pragma: no cover
    from .choreography import Project, SectionSpec

SUBDIVISIONS = (1, 2, 3, 4)       # grid resolutions: whole, half, third, quarter beats
SUBDIVISION_NAMES = {1: "beat", 2: "½ beat", 3: "⅓ beat", 4: "¼ beat"}
TIME_SIGNATURES = ("2/4", "3/4", "4/4", "5/4", "6/8", "7/8", "9/8", "12/8")  # suggestions, not a limit
BEAT_TOLERANCE = 0.05             # seconds: a time this close before a beat counts as on it
# A section that opens with at least (1 - LATE_START) of a beat of silence before its first beat started a
# little after a beat that fell just before it: that earlier beat is its "one" (bar grid anchoring).
GRID_DETECTED, GRID_STEADY = "detected", "steady"  # [beats] grid: follow the detector, or space evenly
GRIDS = (GRID_DETECTED, GRID_STEADY)
LATE_START = 0.25                 # beats
# Beat fractions a position can sit on (the union of the half, third and quarter grids).
_FRACTIONS = (0.0, 0.25, 1 / 3, 0.5, 2 / 3, 0.75, 1.0)


@dataclass(frozen=True)
class Meter:
    numerator: int = 4
    denominator: int = 4

    @property
    def compound(self) -> bool:
        return self.denominator >= 8 and self.numerator % 3 == 0 and self.numerator > 3

    @property
    def beats_per_bar(self) -> int:
        """Counted (tracked) beats per bar: 4 in 4/4, 3 in 3/4, 2 in 6/8, 4 in 12/8, 7 in 7/8."""
        return self.numerator // 3 if self.compound else self.numerator

    @property
    def division(self) -> int:
        """How a beat naturally splits: 3 in compound meters, else 2."""
        return 3 if self.compound else 2

    def __str__(self) -> str:
        return f"{self.numerator}/{self.denominator}"


def parse_meter(text: str | None) -> Meter:
    """'3/4' -> Meter(3, 4). Raises ValueError for anything that isn't N/D with D a power of two."""
    if text is None or not str(text).strip():
        return Meter()
    try:
        n, d = (int(x) for x in str(text).replace(" ", "").split("/"))
    except ValueError:
        raise ValueError(f"Time signature '{text}' should look like 4/4, 3/4 or 6/8") from None
    if not 1 <= n <= 32 or d not in (1, 2, 4, 8, 16, 32):
        raise ValueError(f"Time signature '{text}' should look like 4/4, 3/4 or 6/8")
    return Meter(n, d)


def section_meter(project: Project, spec: SectionSpec | None = None) -> Meter:
    """The time signature in force for a section: its own if it sets one, else the project's."""
    own = getattr(spec, "time_signature", None) if spec is not None else None
    return parse_meter(own or project.beats.time_signature)


def tidy(beats: float) -> float | int:
    """A beat count rounded to the grid (twelfths cover halves, thirds and quarters); whole counts as int."""
    v = round(beats * 12) / 12
    return round(v) if abs(v - round(v)) < 1e-9 else round(v, 4)


def format_beats(beats: float) -> str:
    """2 -> '2', 2.5 -> '2½', 0.25 -> '¼', 1.333 -> '1⅓'."""
    whole = math.floor(beats + 1e-6)
    frac = beats - whole
    glyph = {0.25: "¼", 1 / 3: "⅓", 0.5: "½", 2 / 3: "⅔", 0.75: "¾"}
    for f, g in glyph.items():
        if abs(frac - f) < 0.01:
            return f"{whole or ''}{g}"
    return f"{whole}" if frac < 0.01 else f"{beats:.2f}"


def beat_numbers(beats: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Each beat's number counted from the first (a gap of two beats skips a number), and the median
    interval used to count them. None with fewer than two beats."""
    b = np.sort(np.asarray(beats, dtype=float))
    if len(b) < 2:
        return None
    d = np.diff(b)
    median = float(np.median(d))
    if median <= 0:
        return None
    return np.concatenate([[0.0], np.cumsum(np.maximum(1, np.round(d / median)))]), median


def fitted_period(beats: np.ndarray) -> float | None:
    """The song's beat length (seconds) as a straight line through all its beats, or None with fewer than two.

    Steadier than the median interval: a beat tracker's intervals come in whole analysis frames (a 0.5 s beat
    shows as 0.488 or 0.511 s, "117.5 BPM"), and single beats pulled towards a drum hit average out.
    """
    counted = beat_numbers(beats)
    if counted is None:
        return None
    n, median = counted
    if len(n) < 3:
        return median
    slope = float(np.polyfit(n, np.sort(np.asarray(beats, dtype=float)), 1)[0])
    return slope if slope > 0 else median


class BeatGrid:
    """Beat times (sorted, seconds) as a continuous beat count: beat k sits at position k."""

    def __init__(self, beats: Sequence[float] | np.ndarray) -> None:
        self.beats = np.asarray(beats, dtype=float)

    def __len__(self) -> int:
        return len(self.beats)

    def _period(self, i: int) -> float:
        b = self.beats
        if len(b) < 2:
            return 0.5
        i = int(np.clip(i, 0, len(b) - 2))
        return float(b[i + 1] - b[i])

    def position(self, t: float) -> float:
        """Beat position of time t (fractional), extrapolating past either end at the nearest tempo."""
        b = self.beats
        if not len(b):
            return 0.0
        if t <= b[0]:
            return (t - b[0]) / self._period(0)
        if t >= b[-1]:
            return len(b) - 1 + (t - b[-1]) / self._period(len(b) - 2)
        i = int(np.searchsorted(b, t, side="right") - 1)
        return i + (t - b[i]) / (b[i + 1] - b[i])

    def time_at(self, pos: float) -> float:
        """Time of beat position `pos` (inverse of `position`)."""
        b = self.beats
        if not len(b):
            return 0.0
        if pos <= 0:
            return float(b[0] + pos * self._period(0))
        if pos >= len(b) - 1:
            return float(b[-1] + (pos - (len(b) - 1)) * self._period(len(b) - 2))
        i = math.floor(pos)
        return float(b[i] + (pos - i) * (b[i + 1] - b[i]))

    def anchor(self, t: float) -> float:
        """The grid position a shot starting (or ending) at t counts from.

        On a beat (or up to BEAT_TOLERANCE before one): that beat. On a half, third or quarter of a beat
        (within a quarter of a sixteenth, at most BEAT_TOLERANCE): that point. Anywhere else, e.g. a
        section that starts between beats: the last beat before t, so "4 beats from here" ends on the
        4th beat after t.
        """
        b = self.beats
        if not len(b):
            return 0.0
        k = int(np.searchsorted(b, t + BEAT_TOLERANCE, side="right")) - 1  # last beat <= t (+ tolerance)
        if 0 <= k < len(b) and abs(b[k] - t) <= BEAT_TOLERANCE:
            return float(k)
        if 0 <= k < len(b) - 1:
            period = b[k + 1] - b[k]
            tol = min(BEAT_TOLERANCE, period / 16)
            frac = (t - b[k]) / period
            f = min(_FRACTIONS, key=lambda x: abs(x - frac))
            if abs(f - frac) * period <= tol and 0 < f < 1:
                return k + f
        return float(k)

    def count(self, a: float, b: float) -> float | int:
        """Length in beats (to the nearest twelfth) of a shot from time a to time b."""
        return tidy(max(0.0, self.anchor(b) - self.anchor(a)))

    def ticks(self, subdivision: int, lo: float | None = None, hi: float | None = None) -> np.ndarray:
        """Grid times at 1/subdivision of a beat between the first and last beat (within [lo, hi])."""
        b = self.beats
        if not len(b):
            return b
        if len(b) == 1 or subdivision <= 1:
            out = b
        else:
            steps = np.arange(subdivision) / subdivision
            out = np.concatenate([b[:-1, None] + steps[None, :] * np.diff(b)[:, None]]).ravel()
            out = np.append(out, b[-1])
        if lo is not None:
            out = out[out >= lo - 1e-9]
        if hi is not None:
            out = out[out <= hi + 1e-9]
        return out

    def snap(self, t: float, subdivision: int = 1) -> float:
        """Nearest grid time to t at 1/subdivision of a beat (t itself without beats)."""
        ticks = self.ticks(subdivision)
        if not len(ticks):
            return t
        return float(ticks[np.argmin(np.abs(ticks - t))])

    def downbeats(self, beats_per_bar: int, phase: int = 0) -> np.ndarray:
        """The first beat of each bar, the first bar starting `phase` beats after the first beat."""
        return self.beats[phase::beats_per_bar] if beats_per_bar > 0 else self.beats

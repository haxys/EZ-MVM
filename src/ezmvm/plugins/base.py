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
from typing import Any, ClassVar, Sequence

import numpy as np


class Plugin(ABC):
    name: ClassVar[str]
    description: ClassVar[str] = ""

    def __init__(self, **options: Any) -> None:
        self.options = options


# --------------------------------------------------------------------------- transitions
class Transition(Plugin):
    """Joins two video streams in an FFmpeg filtergraph.

    `left` is everything rendered so far, `right` is the next shot. The transition starts at
    `offset` seconds into `left` (always on a beat) and lasts `duration` seconds.
    """

    #: False for hard cuts: the planner then gives this transition zero duration.
    uses_duration: ClassVar[bool] = True

    @abstractmethod
    def filter(self, left: str, right: str, out: str, offset: float, duration: float) -> str:
        """Return a filtergraph fragment reading [left] and [right] and writing [out]."""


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


class Overlay(Plugin):
    """Draws something over the main video (watermark, logo bug, lyrics, ...)."""

    @abstractmethod
    def filter(self, ctx: OverlayContext, inp: str, out: str) -> str:
        """Return a filtergraph fragment reading [inp] and writing [out]."""

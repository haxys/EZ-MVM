"""Preview playback's start marker, kept apart from Qt so it can be tested on its own.

Clicking the timeline sets where playback starts. Pausing leaves the playhead where it stopped, but the
next Play starts again from the marker, so one passage can be run through again and again without
moving the playhead back each time. A new click moves the marker, and so do the arrow keys, which
step it along the beat grid (`step_from`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ezmvm.grid import BeatGrid

END_MARGIN = 0.05  # seconds: a start this close to the end has nothing left to play


@dataclass
class PlayStart:
    """Where Play begins, in output seconds."""

    at: float = 0.0

    def set(self, t: float) -> None:
        self.at = max(0.0, t)

    def reset(self) -> None:
        self.at = 0.0

    def play_from(self, duration: float) -> float:
        """The time to start playing from: the marker, or the top when it is at or past the end."""
        return self.at if self.at < duration - END_MARGIN else 0.0


# Arrow-key step sizes: a beat (arrow), an eighth of a beat (Shift+arrow), a bar (Ctrl/Cmd+arrow).
BEAT, EIGHTH, BAR = "beat", "eighth", "bar"
_ON_STOP = 1e-3  # seconds: this close to a stop counts as on it, so the next press moves on


def step_from(t: float, direction: int, unit: str, beats: Sequence[float] | np.ndarray,
              downbeats: Sequence[float] | np.ndarray) -> float:
    """The next stop after `t` (direction +1) or before it (-1) on the beat, eighth-beat or bar grid.

    The top of the song is always a stop, so Left from before the first beat goes to 0. With no stop
    ahead (past the last beat, or the last bar) the time stays where it is.
    """
    if unit == BAR:
        grid = np.asarray(downbeats, dtype=float)
    else:
        grid = BeatGrid(beats).ticks(8 if unit == EIGHTH else 1)
    stops = np.unique(np.append(grid, 0.0))
    if direction > 0:
        ahead = stops[stops > t + _ON_STOP]
        return float(ahead[0]) if len(ahead) else t
    behind = stops[stops < t - _ON_STOP]
    return float(behind[-1]) if len(behind) else 0.0

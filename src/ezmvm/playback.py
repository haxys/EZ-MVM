"""Preview playback's start marker, kept apart from Qt so it can be tested on its own.

Clicking the timeline sets where playback starts. Pausing leaves the playhead where it stopped, but the
next Play starts again from the marker, so one passage can be run through again and again without
moving the playhead back each time. A new click moves the marker.
"""

from __future__ import annotations

from dataclasses import dataclass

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

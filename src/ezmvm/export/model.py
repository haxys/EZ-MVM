"""An edit list: the resolved timeline flattened to what every editor understands (tracks of cuts, dissolves and
markers), with times on the output's frame grid. Exporters (plugins in the `exporters` group) write it out."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Cut:
    """One piece of media on a track, from frame `start` for `frames` frames."""

    start: int                  # timeline frame where it appears
    frames: int                 # how long it stays on the timeline
    source: Path | None         # media file; None = a solid color placeholder
    in_frame: int = 0           # first frame used from the source (at the timeline's frame rate)
    rate: float = 1.0           # playback speed (1.05 = 5% faster); editors that can't retime play it at 1.0
    name: str = ""
    color: str | None = None    # placeholder color, "#rrggbb"
    dissolve: int = 0           # frames of cross-dissolve from the previous cut on this track, starting at `start`
    still: bool = False         # a still image (logo opener)

    @property
    def end(self) -> int:
        return self.start + self.frames


@dataclass
class Track:
    name: str
    kind: str                   # "video" or "audio"
    cuts: list[Cut] = field(default_factory=list)


@dataclass
class Marker:
    """A note at a moment of the timeline: section starts, and how to rebuild multi-panel shots."""

    frame: int
    name: str
    kind: str = "section"       # "section" or "shot"
    color: str = "#3b6fd8"


@dataclass
class EditList:
    name: str
    fps: int
    width: int
    height: int
    frames: int                 # total length
    video: list[Track] = field(default_factory=list)   # bottom (V1) first; higher tracks cover lower ones
    audio: list[Track] = field(default_factory=list)   # A1 (the song) first
    markers: list[Marker] = field(default_factory=list)
    #: What the edit list could not carry over from the project, in plain words (each exporter adds its own).
    dropped: list[str] = field(default_factory=list)

    def seconds(self, frames: int) -> float:
        return frames / self.fps

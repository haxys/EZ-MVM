"""The FootageCatalog port: the only way the timeline learns facts about clip files.

The timeline asks whether a clip exists, how long it is and what shape it is. Production code answers from
the files on disk (ezmvm.media.ProbeCatalog, which runs FFmpeg and caches what it learns); tests answer from
memory (InMemoryCatalog), so a timeline can be resolved without any video files.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Protocol, runtime_checkable

SHAPES = ("horizontal", "vertical", "square")


def shape_of_size(width: float, height: float) -> str:
    """A frame's shape: "square" within 5% of 1:1, else "vertical" (portrait) or "horizontal"."""
    ratio = width / height
    return "square" if 0.95 <= ratio <= 1.05 else ("vertical" if ratio < 1 else "horizontal")


@dataclass(frozen=True)
class ClipFacts:
    duration: float | None           # seconds; None when the container doesn't say
    has_video: bool = True
    shape: str = "horizontal"        # as displayed (rotation applied): one of SHAPES


@runtime_checkable
class FootageCatalog(Protocol):
    def exists(self, path: Path) -> bool:
        """Is there a file at `path`?"""

    def facts(self, path: Path) -> ClipFacts:
        """Facts about the clip at `path`. Raises FileNotFoundError (or another error) if it can't be read."""


class InMemoryCatalog:
    """A catalog of made-up clips, keyed by path. For tests, and for planning an edit before the footage exists."""

    def __init__(self, clips: Mapping[str | Path, ClipFacts]) -> None:
        self._clips = {Path(p): f for p, f in clips.items()}

    def exists(self, path: Path) -> bool:
        return Path(path) in self._clips

    def facts(self, path: Path) -> ClipFacts:
        try:
            return self._clips[Path(path)]
        except KeyError:
            raise FileNotFoundError(path) from None

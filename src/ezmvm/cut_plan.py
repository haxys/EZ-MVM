"""Pending cuts for splitting one clip into several, kept apart from Qt so it can be tested on its own.

In the beats dialog, C marks a cut at the frame on screen. Nothing is written until the cuts are
committed (scenes.cut_clip then writes one file per part), so marking is free to undo: C again on the
same frame, right-click, or Cancel cuts removes them.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CutPlan:
    """Where one clip (`duration` seconds at `fps`) will be cut. Each cut starts a new part on that frame."""

    duration: float
    fps: float = 30.0
    cuts: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.fps = self.fps or 30.0
        self.cuts = sorted({self.snap(c) for c in self.cuts})

    @property
    def frame(self) -> float:
        return 1.0 / self.fps

    @property
    def part_count(self) -> int:
        return len(self.cuts) + 1

    def snap(self, t: float) -> float:
        """`t` on the start of the frame it falls in (the frame on screen there)."""
        return round(round(t * self.fps) / self.fps, 3)

    def at(self, t: float) -> float | None:
        """The cut on the same frame as `t`, if any."""
        t = self.snap(t)
        return next((c for c in self.cuts if abs(c - t) < self.frame / 2), None)

    def add(self, t: float) -> float:
        """Add a cut on the frame at `t`; returns where it went. Raises ValueError at the very start or end."""
        t = self.snap(t)
        if t < self.frame or t > self.duration - self.frame:
            raise ValueError("A cut must leave at least one frame on each side (not the clip's very start or end).")
        if self.at(t) is None:
            self.cuts = sorted(self.cuts + [t])
        return t

    def remove_near(self, t: float, within: float) -> float | None:
        """Remove the cut closest to `t` if it is no further than `within` seconds; returns it."""
        if not self.cuts:
            return None
        best = min(self.cuts, key=lambda c: abs(c - t))
        if abs(best - t) > within:
            return None
        self.cuts.remove(best)
        return best

    def toggle(self, t: float) -> tuple[str, float]:
        """Remove the cut on this frame, or add one: ("removed" | "added", time)."""
        hit = self.at(t)
        if hit is not None:
            self.cuts.remove(hit)
            return "removed", hit
        return "added", self.add(t)

    def clear(self) -> None:
        self.cuts = []

    def spans(self) -> list[tuple[float, float]]:
        """(start, end) of each part, in seconds into the clip."""
        edges = [0.0, *self.cuts, self.duration]
        return list(zip(edges, edges[1:]))

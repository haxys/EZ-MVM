"""The resolved timeline: what plays when, slot by slot. Built by ezmvm.timeline.build_timeline, read by the
renderer, the animatic and the timeline editor."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..choreography import EffectSpec
from ..grid import BeatGrid, Meter
from ..plugins import TimeMap


@dataclass
class Slot:
    """Resolved content for one layout slot."""

    clip: Path | None          # None = placeholder
    start: float               # in-point (seconds into the clip)
    label: str
    color: str
    sync: bool = True          # line up the clip's visual beats with the music
    rate: float = 1.0          # playback speed chosen by beat sync
    beat_hits: int = 0         # visual beats landing on a music beat
    audio: bool = False        # mix the clip's own sound with the music
    volume: float = 1.0
    follows: int | None = None  # index of the previous shot's slot this one continues
    time_map: TimeMap | None = None  # set by a retiming effect (speed ramp); overrides `rate`
    name: str = ""             # the layout's name for this slot, e.g. "left"
    follow: str | None = None  # name of the previous shot's slot this one continues (see `follows`)
    align: str | None = None   # "left", "center" or "right"; None: centred, or kept in place if it follows
    misfit: str | None = None  # why the clip can't fill its panel (a vertical clip in a wide one), else None


@dataclass
class TimelineShot:
    start: float               # output time at which the shot appears
    end: float                 # output time of the next cut
    section: int
    layout: str
    slots: list[Slot]
    transition: str | None     # into the next shot; None for the last shot
    transition_duration: float = 0.0
    label: str = ""
    spec_index: int | None = None  # index in its section's explicit `shots`, None if generated
    effects: list[EffectSpec] = field(default_factory=list)
    pattern: str | None = None     # the pattern auto-fill made this shot from, if any

    @property
    def length(self) -> float:
        """Footage needed: the slot plus the overlap consumed by the outgoing transition."""
        return self.end - self.start + self.transition_duration


@dataclass
class TimelineSection:
    name: str
    start: float
    end: float
    color: str
    beats: np.ndarray          # beat times inside [start, end)
    bpm: float | None
    spec_index: int = 0        # index in project.sections (0 for the implicit whole-song section)
    meter: Meter = field(default_factory=Meter)  # time signature
    bar_phase: int = 0         # beats before the first downbeat (the bar grid runs on from earlier sections)
    first_bar: int = 1         # song-wide number of the section's first downbeat
    keys: list[float] = field(default_factory=list)  # key beats inside the section: auto-fill cuts on them
    # The lead-up: beats projected back from the song's first key beat at its tempo (also at the front of
    # `beats`; their bars are numbered 0, -1, -2... back from bar 1). Auto-fill lines its phrases up to end
    # on `lead_until`, the first key beat.
    lead_beats: np.ndarray = field(default_factory=lambda: np.array([]))
    lead_until: float | None = None

    @property
    def grid(self) -> BeatGrid:
        return BeatGrid(self.beats)

    @property
    def downbeats(self) -> np.ndarray:
        """The first beat of each bar (song-wide bar grid, see ezmvm.timeline.sections.number_bars)."""
        return self.grid.downbeats(self.meter.beats_per_bar, self.bar_phase)


@dataclass
class Timeline:
    duration: float
    sections: list[TimelineSection]
    shots: list[TimelineShot] = field(default_factory=list)

    @property
    def beats(self) -> np.ndarray:
        parts = [s.beats for s in self.sections if len(s.beats)]
        return np.concatenate(parts) if parts else np.array([])

    @property
    def cuts(self) -> list[float]:
        return [s.start for s in self.shots] + [self.duration]

    @property
    def downbeats(self) -> np.ndarray:
        parts = [s.downbeats for s in self.sections if len(s.beats)]
        return np.concatenate(parts) if parts else np.array([])



def _slot_text(s: Slot) -> str:
    cont = "..." if s.follows is not None else ""
    if s.clip is None:
        return f"{cont}[{s.label}]"
    text = f"{cont}{s.clip.name}@{s.start:.2f}"
    if s.misfit:
        text += f" ✕ INVALID ({s.misfit.lower()})"
    if s.beat_hits:
        text += f" ♪{s.beat_hits}"
    if s.time_map is not None:
        from ..effects import describe_map
        text += f" {describe_map(s.time_map)}"
    elif abs(s.rate - 1.0) > 1e-3:
        text += f" x{s.rate:.2f}"
    if s.audio:
        text += f" +sound {s.volume * 100:.0f}%"
    return text


def describe(tl: Timeline) -> str:
    """Plain-text table of the timeline, for the CLI."""
    lines = []
    for si, sec in enumerate(tl.sections):
        bpm = f"{sec.bpm:.1f} BPM" if sec.bpm else "no beat"
        lines.append(f"== {sec.name}  {sec.start:7.2f}s - {sec.end:7.2f}s  ({bpm}, {sec.meter}, "
                     f"{len(sec.beats)} beats, {len(sec.downbeats)} bars)")
        if len(sec.lead_beats):
            lines.append(f"   lead-up: {len(sec.lead_beats)} beats before the first beat, from bar {sec.first_bar}")
        for shot in (s for s in tl.shots if s.section == si):
            content = " | ".join(_slot_text(s) for s in shot.slots)
            trans = f"-> {shot.transition} {shot.transition_duration:.2f}s" if shot.transition else ""
            fx = f"  fx: {', '.join(e.type for e in shot.effects)}" if shot.effects else ""
            lines.append(f"   {shot.start:7.2f}s  {shot.end - shot.start:5.2f}s  {shot.layout:<16} {content}  {trans}{fx}")
    return "\n".join(lines)

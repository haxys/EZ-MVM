"""Cutting a section into shots: the user's explicit shots first, then a gap filler for the rest.

Which filler runs is a strategy picked from the section's variety settings:

- `GridFill` cuts every N beats (`beats.every`, or the section's own `every`);
- `VariedFill` keeps the N-beat phrase lines but varies what happens inside them (lengths, syncopation, swing);
- `PatternFill` (pattern_fill.py) drops in little multi-shot patterns that change layout and carry clips over.

A new way to fill a gap is a new class with a `fill(gap)` method and one line in `choose_filler`.
"""

from __future__ import annotations

import dataclasses
import random
from dataclasses import dataclass
from typing import Protocol

from ..choreography import Project, SectionSpec, VarietySettings
from ..timeline.model import TimelineSection
from .cuts import beats_after, choose_cuts, variety_cuts
from .draft import ShotDraft


@dataclass
class Gap:
    """The stretch of a section that explicit shots leave to auto-fill."""

    index: int                 # the section's index in the timeline
    spec: SectionSpec
    section: TimelineSection
    start: float               # where the gap starts (seconds); it runs to the section's end
    first: int                 # index in section.beats of the first beat after `start`
    offset: int                # beats to skip before the first cut (beats.offset, first section only)
    every: int                 # phrase length in beats
    min_shot: float            # shortest shot allowed (seconds)
    shots_before: int          # shots already planned in this section (for labels)

    def label(self, n: int) -> str:
        return f"{self.spec.name} {n}"

    def plain(self, a: float, b: float, label_number: int) -> ShotDraft:
        """A generated shot in the section's own layout and effects."""
        return ShotDraft(a, b, self.index, self.spec.layout, [], None, None, self.label(label_number), None,
                         list(self.spec.effects or []))


class GapFiller(Protocol):
    def fill(self, gap: Gap, variety: VarietySettings, rng: random.Random) -> list[ShotDraft]:
        """Shots covering the gap, from its start to the end of its section."""


class GridFill:
    """Cut every `every` beats, never closer than `min_shot`."""

    def fill(self, gap: Gap, variety: VarietySettings, rng: random.Random) -> list[ShotDraft]:
        sec = gap.section
        ahead = beats_after(sec.beats, gap.start)
        cuts = choose_cuts(ahead[gap.every - 1:], gap.start, sec.end, gap.every, gap.offset, gap.min_shot)
        return [gap.plain(a, b, gap.shots_before + n + 1) for n, (a, b) in enumerate(zip(cuts, cuts[1:]))]


class VariedFill:
    """Keep every phrase line, vary the shots inside (see cuts.variety_cuts)."""

    def fill(self, gap: Gap, variety: VarietySettings, rng: random.Random) -> list[ShotDraft]:
        sec = gap.section
        cuts = variety_cuts(sec, gap.start, gap.first, gap.every, gap.offset, gap.min_shot, variety, rng)
        return [gap.plain(a, b, gap.shots_before + n + 1) for n, (a, b) in enumerate(zip(cuts, cuts[1:]))]


def choose_filler(variety: VarietySettings | None, patterns: GapFiller | None) -> GapFiller:
    if patterns is not None and variety is not None and variety.layouts:
        return patterns
    if variety is not None and (variety.lengths or variety.syncopation or variety.swing):
        return VariedFill()
    return GridFill()


def explicit_shots(i: int, spec: SectionSpec, sec: TimelineSection, min_shot: float, every: int
                   ) -> tuple[list[ShotDraft], float]:
    """The section's own shots, laid end to end on its beat grid. Returns them and where they end.

    A shot that is N beats long ends on the Nth beat after it starts, so a section that begins on a
    downbeat with `every = 4` cuts on beats 5, 9, 13, ... (counting the first beat as 1). Explicit shots
    may be fractional (2.5 beats): the cut lands that far along the beat grid, between two beats.
    """
    drafts: list[ShotDraft] = []
    pos = sec.start
    grid = sec.grid
    last = len(sec.beats) - 1
    for n, shot in enumerate(spec.shots):
        if pos >= sec.end - 1e-6:
            break
        count = shot.beats or every
        target = grid.anchor(pos) + count
        end = grid.time_at(target) if target <= last + 1e-6 else sec.end
        if end <= pos + 0.02:  # a fraction of a beat counted from a beat before an off-grid start
            later = grid.ticks(12, lo=pos + 0.03)
            end = float(later[0]) if len(later) else sec.end
        if sec.end - end < min_shot:  # don't leave a sliver at the end of the section
            end = sec.end
        effects = shot.effects if shot.effects is not None else (spec.effects or [])
        drafts.append(ShotDraft(pos, end, i, shot.layout or spec.layout, shot.slots, shot.transition,
                                shot.transition_duration, shot.label or f"{spec.name} {n + 1}", n, list(effects)))
        pos = end
    return drafts, pos


def plan_section(i: int, spec: SectionSpec, sec: TimelineSection, project: Project,
                 variety: VarietySettings, rng: random.Random,
                 patterns: GapFiller | None = None) -> list[ShotDraft]:
    """Cut one section into shots: explicit shots first, generated shots for whatever is left.

    Auto-fill cuts on every key beat in what is left and counts its phrases again from there, so the shots
    line up with the music again after a pause or a shift. Each stretch between key beats is filled as if it
    were a section of its own. The lead-up before the song's first key beat counts its phrases back from that
    key beat, so they end on bar 1."""
    every = spec.every or project.beats.every
    min_shot = project.beats.min_shot
    drafts, pos = explicit_shots(i, spec, sec, min_shot, every)
    stops = [k for k in sec.keys if k - pos >= min_shot - 0.03 and sec.end - k >= min_shot - 0.03] + [sec.end]
    filler = choose_filler(variety, patterns)
    for stop in stops:
        if pos >= sec.end - 1e-6:
            break
        part = sec if stop >= sec.end else dataclasses.replace(sec, end=stop, beats=sec.beats[sec.beats < stop - 1e-6])
        ahead = beats_after(part.beats, pos)
        offset = project.beats.offset if not drafts and i == 0 else 0
        if sec.lead_until is not None and stop <= sec.lead_until + 1e-6:
            # The lead-up counts its phrases back from the first key beat: a first shot up to the first phrase
            # line far enough in, then whole phrases.
            lines = [float(t) for t in ahead[len(ahead) % every::every] if t - pos >= min_shot - 0.03]
            if lines and stop - lines[0] >= min_shot - 0.03:
                drafts.append(ShotDraft(pos, lines[0], i, spec.layout, [], None, None,
                                        f"{spec.name} {len(drafts) + 1}", None, list(spec.effects or [])))
                pos = lines[0]
                ahead = beats_after(part.beats, pos)
            offset = 0
        gap = Gap(i, spec, part, pos, len(part.beats) - len(ahead), offset, every, min_shot, len(drafts))
        drafts += filler.fill(gap, variety, rng)
        pos = stop
    return drafts


__all__ = ["Gap", "GapFiller", "GridFill", "VariedFill", "choose_filler", "explicit_shots", "plan_section"]

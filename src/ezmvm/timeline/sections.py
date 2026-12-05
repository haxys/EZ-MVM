"""Sections of the song and their beat grids."""

from __future__ import annotations

import numpy as np

from ..choreography import Project, SectionSpec
from ..grid import BEAT_TOLERANCE, section_meter
from .colors import SECTION_COLORS
from .model import TimelineSection


def section_specs(project: Project, duration: float) -> list[SectionSpec]:
    if project.sections:
        return project.sections
    return [SectionSpec(name="Song", start=0.0)]


def section_grid(spec: SectionSpec, start: float, end: float, detected: np.ndarray) -> np.ndarray:
    """Beat times inside [start, end): a fixed BPM grid if the section sets one, else detected beats."""
    if spec.bpm:
        period = 60.0 / spec.bpm
        if spec.first_beat is not None:
            anchor = spec.first_beat
        else:  # phase the grid to the detected beat nearest the section start
            inside = detected[(detected >= start - period) & (detected < end)]
            anchor = float(inside[np.argmin(np.abs(inside - start))]) if len(inside) else start
        k0 = np.ceil((start - anchor) / period - 1e-9)
        grid = anchor + period * np.arange(k0, k0 + (end - start) / period + 2)
        return grid[(grid >= start - 1e-9) & (grid < end - 1e-9)]
    return detected[(detected >= start) & (detected < end)]



def resolve_sections(project: Project, detected: np.ndarray, duration: float
                     ) -> tuple[list[SectionSpec], list[TimelineSection]]:
    """The sections that fall inside the song, each with its bounds, beat grid, tempo and meter, plus the
    spec each came from. Gaps between sections join the section before them, so the video never goes blank."""
    specs = section_specs(project, duration)
    kept_specs: list[SectionSpec] = []
    sections: list[TimelineSection] = []
    for i, spec in enumerate(specs):
        start = max(0.0, spec.start)
        nxt = specs[i + 1].start if i + 1 < len(specs) else duration
        end = min(spec.end if spec.end is not None else nxt, duration)
        if end - start <= 0.05:
            continue
        color = spec.color or SECTION_COLORS[i % len(SECTION_COLORS)]
        sections.append(TimelineSection(spec.name, start, end, color, np.array([]), None, i,
                                        section_meter(project, spec if project.sections else None)))
        kept_specs.append(spec)
    if not sections:
        raise ValueError("No sections fall inside the song")
    # Gaps between sections become part of the previous section, so the video never goes blank.
    for a, b in zip(sections, sections[1:]):
        a.end = b.start
    sections[0].start, sections[-1].end = 0.0, duration
    for spec, sec in zip(kept_specs, sections):
        sec.beats = section_grid(spec, sec.start, sec.end, detected)
        sec.bpm = spec.bpm or (float(60 / np.median(np.diff(sec.beats))) if len(sec.beats) > 2 else None)
    number_bars(sections)
    return kept_specs, sections


def number_bars(sections: list[TimelineSection]) -> None:
    """Lay one bar grid over the whole song, setting each section's `bar_phase` and `first_bar`.

    Bars run on across consecutive sections in the same time signature, so a section boundary never moves
    the downbeats, even when it sits a hair after a beat (that beat then belongs to the section before) or
    the section has its own BPM grid. Within such a run, the grid is anchored on the first section that
    starts on a beat (within BEAT_TOLERANCE) and holds at least a bar of beats: a short pickup section
    before it can't anchor it. With no such section the run counts from its first beat. A section that
    changes the time signature starts a new bar on its first beat. Bar numbers run on through the song.
    """
    runs: list[list[TimelineSection]] = []
    for sec in sections:
        if runs and runs[-1][-1].meter == sec.meter:
            runs[-1].append(sec)
        else:
            runs.append([sec])
    bars_so_far = 0
    for r, run in enumerate(runs):
        bpb = max(1, run[0].meter.beats_per_bar)
        # Run-wide beat index of each section's first beat, counting beats missing between two grids.
        bases, idx, prev_last, period = [], 0, None, None
        for sec in run:
            b = sec.beats
            if len(b) and prev_last is not None and period:
                idx += max(0, round((b[0] - prev_last) / period) - 1)
            bases.append(idx)
            if len(b):
                idx += len(b)
                prev_last = float(b[-1])
                if len(b) > 1:
                    period = float(np.median(np.diff(b)))
        times = np.concatenate([s.beats for s in run]) if any(len(s.beats) for s in run) else np.array([])
        index = np.concatenate([base + np.arange(len(s.beats)) for s, base in zip(run, bases)]) \
            if len(times) else np.array([], dtype=int)
        anchor = next((base for s, base in zip(run, bases) if len(s.beats)), 0)
        if r == 0:  # a meter change anchors on its first beat; the song's first run on its first true "one"
            for sec in run:
                if len(sec.beats) < bpb:
                    continue
                near = np.flatnonzero(np.abs(times - sec.start) <= BEAT_TOLERANCE)
                if len(near):
                    anchor = int(index[near[0]])
                    break
        for sec, base in zip(run, bases):
            sec.bar_phase = (anchor - base) % bpb
            sec.first_bar = bars_so_far + 1
            bars_so_far += len(sec.downbeats)

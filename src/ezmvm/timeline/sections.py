"""Sections of the song and their beat grids."""

from __future__ import annotations

import numpy as np

from ..choreography import Project, SectionSpec
from ..grid import section_meter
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
    return kept_specs, sections

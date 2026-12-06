"""Sections of the song and their beat grids."""

from __future__ import annotations

import numpy as np

from ..choreography import Project, SectionSpec
from ..grid import BEAT_TOLERANCE, LATE_START, fitted_period, section_meter
from .colors import SECTION_COLORS
from .beat_grid import song_beats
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
    spec each came from. Gaps between sections join the section before them, so the video never goes blank.

    `detected` are the beats as the detector found them; beat_grid.song_beats turns them into the song's beats
    (lined up to the key beats, the first one starting bar 1, or a steady grid from them). Each section lists
    the key beats inside it (`keys`), where auto-fill must cut."""
    detected, keys = song_beats(project, detected, duration)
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
        if spec.bpm:  # a fixed-tempo grid is re-phased on each key beat in it, like detected beats are
            sec.beats = _rephase(sec.beats, 60.0 / spec.bpm, [k for k in keys if sec.start - 1e-6 <= k < sec.end],
                                 sec.end)
        if keys:  # a section's own BPM grid doesn't reach back before the first beat either
            sec.beats = sec.beats[sec.beats >= keys[0] - 1e-6]
        sec.keys = [k for k in keys if sec.start + BEAT_TOLERANCE < k < sec.end - BEAT_TOLERANCE]
        sec.bpm = spec.bpm or (float(60 / np.median(np.diff(sec.beats))) if len(sec.beats) > 2 else None)
    number_bars(sections, keys)
    if keys:
        project_lead_up(sections, keys[0])
    return kept_specs, sections


LEAD_TEMPO_BEATS = 16  # beats from the first key beat on that set the lead-up's tempo


def project_lead_up(sections: list[TimelineSection], first: float) -> None:
    """Add the lead-up: beats counted back from the song's first beat `first` at the tempo of the beats after
    it, down to the start of the song. They become the sections' first beats (auto-fill cuts on them, and
    `lead_until` lines its phrases up to end on `first`), and the bar grid runs back over them in the first
    beat's time signature: bar 0 (the pickup bar, as in sheet music) ends on `first`, then -1, -2... A partial
    bar at the very start has no downbeat. Nothing when not even one beat fits before `first`."""
    after = np.concatenate([s.beats for s in sections])
    after = np.sort(after[after >= first - 1e-6])[:LEAD_TEMPO_BEATS + 1]
    period = fitted_period(after)
    if not period:
        return
    count = int(np.floor(first / period + 0.05))  # a beat a hair before the start of the song counts, at 0
    if count < 1:
        return
    home = next((s for s in sections if s.start - 1e-6 <= first < s.end), sections[0])
    bpb = max(1, home.meter.beats_per_bar)
    times = np.maximum(0.0, first - period * np.arange(count, 0, -1))  # oldest first
    ago = np.arange(count, 0, -1)  # how many beats before the first beat
    for sec in sections:
        inside = (times >= sec.start - 1e-6) & (times < sec.end - 1e-6)
        if not inside.any():
            continue
        lead, n = times[inside], ago[inside]
        sec.lead_beats = lead
        sec.lead_until = first
        sec.beats = np.concatenate([lead, sec.beats[sec.beats >= first - 1e-6]])
        sec.bar_phase = int(n[0] % bpb)
        sec.first_bar -= int(np.count_nonzero(n % bpb == 0))


def _rephase(grid: np.ndarray, period: float, keys: list[float], end: float) -> np.ndarray:
    """A fixed-tempo grid restarted on each key beat: beats from half a beat before it on move onto it."""
    for k in keys:
        n = int(np.floor((end - 1e-9 - k) / period)) + 1
        grid = np.concatenate([grid[grid < k - period / 2], k + period * np.arange(max(0, n))])
    return grid[grid < end - 1e-9]


def number_bars(sections: list[TimelineSection], keys: list[float] | None = None) -> None:
    """Lay one bar grid over the whole song, setting each section's `bar_phase` and `first_bar`.

    Bars run on across consecutive sections in the same time signature, so a section boundary never moves
    the downbeats, even when it sits a hair after a beat (that beat then belongs to the section before) or
    the section has its own BPM grid. Within such a run, the grid is anchored on the first section that
    starts on a beat and holds at least a bar of beats: a short pickup section before it can't anchor it.
    "Starts on a beat" is elastic (see `_start_beat`): a section placed a little after a beat, so that it opens
    with nearly a full beat of silence, starts on that earlier beat. With no such section the run counts from
    its first beat. A section that changes the time signature starts a new bar on its first beat (again with
    that elasticity). Bar numbers run on through the song.

    Key beats (times) override that: bar 1 starts on the first one, and a section that starts on a later key
    beat starts a new bar there, like a time-signature change. (A key beat inside a section lines up its beats
    and forces a cut, but leaves the bar count alone: put a section boundary on it to restart the bars.)
    """
    keys = keys or []
    first_key = keys[0] if keys else None

    def starts_on_key(sec: TimelineSection) -> bool:
        return any(abs(sec.start - k) <= BEAT_TOLERANCE for k in keys[1:])

    runs: list[list[TimelineSection]] = []
    for sec in sections:
        if runs and runs[-1][-1].meter == sec.meter and not starts_on_key(sec):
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
        first = next(((s, base) for s, base in zip(run, bases) if len(s.beats)), None)
        anchor = 0 if first is None else first[1]
        pinned = np.flatnonzero(np.abs(times - first_key) <= 1e-6) if first_key is not None and r == 0 \
            else np.array([], dtype=int)
        if len(pinned):  # the song's first beat, set by hand or by a lead-in, is the "one" of bar 1
            anchor = int(index[pinned[0]])
        elif r == 0:  # the song's first run anchors on its first true "one"
            for sec, base in zip(run, bases):
                if len(sec.beats) >= bpb and (start := _start_beat(sec, base, times, index, period)) is not None:
                    anchor = start
                    break
        elif first is not None and first[0] is run[0]:  # a meter change anchors on its first beat
            start = _start_beat(run[0], first[1], times, index, period)
            anchor = first[1] if start is None else start
        for sec, base in zip(run, bases):
            sec.bar_phase = (anchor - base) % bpb
            sec.first_bar = bars_so_far + 1
            bars_so_far += len(sec.downbeats)


def _start_beat(sec: TimelineSection, base: int, times: np.ndarray, index: np.ndarray,
                period: float | None) -> int | None:
    """Run-wide index of the beat `sec` starts on, or None if it starts between beats.

    A beat within BEAT_TOLERANCE of the start counts. So does the beat a period before the section's first
    beat when the section opens with nearly a full beat of silence (at least 1 - LATE_START of a beat): the
    section was placed a little after that beat, which then belongs to the section before or wasn't detected.
    """
    near = np.flatnonzero(np.abs(times - sec.start) <= BEAT_TOLERANCE)
    if len(near):
        return int(index[near[0]])
    b = sec.beats
    if len(b) > 1:
        period = float(np.median(np.diff(b)))
    if len(b) and period and period * (1 - LATE_START) <= b[0] - sec.start <= period + BEAT_TOLERANCE:
        return base - 1
    return None

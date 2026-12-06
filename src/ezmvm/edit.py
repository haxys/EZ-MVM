"""Editing operations on a project's choreography, independent of any GUI.

The timeline editor (and anything else, e.g. future CLI commands) changes the project only through
these functions, so every edit is testable without Qt. They mutate `project.sections` in place and
take a resolved `Timeline` where they need to know what is currently on screen.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

from .choreography import Project, SectionSpec, ShotSpec, SlotSpec
from .grid import SUBDIVISION_NAMES, fitted_period, tidy
from .plugins import Registry
from .timeline import Timeline
from .timeline.colors import SECTION_COLORS
from .timeline.key_beats import SAME, key_beats, lead_in_end

MIN_SECTION = 0.5  # seconds


def ensure_sections(project: Project) -> None:
    """Give a project without sections one explicit section covering the whole song."""
    if not project.sections:
        project.sections = [SectionSpec(name="Song", start=0.0)]


def section_at(tl: Timeline, t: float) -> int:
    """Index (in tl.sections) of the section containing time t."""
    for i, sec in enumerate(tl.sections):
        if sec.start <= t < sec.end:
            return i
    return len(tl.sections) - 1


def shot_at(tl: Timeline, t: float) -> int:
    for k, shot in enumerate(tl.shots):
        if shot.start <= t < shot.end:
            return k
    return len(tl.shots) - 1


def _unique_name(project: Project, base: str) -> str:
    names = {s.name for s in project.sections}
    if base not in names:
        return base
    n = 2
    while f"{base} {n}" in names:
        n += 1
    return f"{base} {n}"


def add_section(project: Project, tl: Timeline, at: float, name: str | None = None) -> int:
    """Split the section containing `at` into two. Returns the new section's index in project.sections.

    The new section inherits the tempo, pacing and layout of the one it splits; explicit shots stay
    with the earlier section (they are cut off at its new end if they no longer fit).
    """
    ensure_sections(project)
    parent_i = tl.sections[section_at(tl, at)].spec_index
    parent = project.sections[parent_i]
    sec = tl.sections[section_at(tl, at)]
    if at - sec.start < MIN_SECTION or sec.end - at < MIN_SECTION:
        raise ValueError(f"Sections must be at least {MIN_SECTION}s long")
    new = SectionSpec(name=name or _unique_name(project, "Section"), start=round(at, 3), bpm=parent.bpm,
                      first_beat=parent.first_beat, time_signature=parent.time_signature,
                      every=parent.every, layout=parent.layout,
                      transitions=list(parent.transitions) if parent.transitions else None,
                      group=parent.group, energy=parent.energy, preset=parent.preset)
    project.sections.insert(parent_i + 1, new)
    if parent.end is not None and parent.end > at:
        parent.end = None
    return parent_i + 1


def remove_section(project: Project, index: int) -> None:
    """Delete a section; the previous one (or the next, for the first) takes over its time."""
    ensure_sections(project)
    if len(project.sections) <= 1:
        raise ValueError("A project needs at least one section")
    removed = project.sections.pop(index)
    if index == 0:
        project.sections[0].start = removed.start


class SectionSuggestion(Protocol):
    """What `apply_section_suggestions` needs of a suggestion (ezmvm.song.SuggestedSection has it)."""

    start: float
    group: str | None
    energy: str

    @property
    def name(self) -> str: ...


# Settings a suggested section takes over from the section that covered its start before.
_INHERITED = ("bpm", "first_beat", "time_signature", "every", "layout", "transitions", "pattern", "effects", "variety",
              "preset")


def pinned_shot_count(project: Project) -> int:
    """How many shots the project's sections pin (shots that replacing the sections would drop)."""
    return sum(len(sec.shots) for sec in project.sections)


def apply_section_suggestions(project: Project, suggestions: Sequence[SectionSuggestion]) -> int:
    """Replace the project's sections with suggested ones. Returns how many pinned shots were dropped.

    Each new section keeps the tempo, meter, pacing, layout, transitions, effects and variety of the old
    section its start fell in, so settings made for the whole song survive. Pinned shots don't: they were
    timed against the old boundaries. Sections in the same repeat group share a color.
    """
    if not suggestions:
        raise ValueError("There are no suggested sections to apply")
    old = list(project.sections) or [SectionSpec(name="Song", start=0.0)]
    dropped = pinned_shot_count(project)
    colors: dict[str, str] = {}
    new: list[SectionSpec] = []
    for s in sorted(suggestions, key=lambda s: s.start):
        before = [sec for sec in old if sec.start <= s.start + 1e-6]
        parent = before[-1] if before else old[0]
        spec = SectionSpec(name=s.name, start=round(float(s.start), 3), group=s.group,
                           energy=s.energy if s.group is not None else None)
        for attr in _INHERITED:
            setattr(spec, attr, copy.deepcopy(getattr(parent, attr)))
        if s.group is not None:
            spec.color = colors.setdefault(s.group, SECTION_COLORS[len(colors) % len(SECTION_COLORS)])
        else:
            spec.color = "#555555"  # a lead-in: neutral
        new.append(spec)
    new[0].start = 0.0
    project.sections = new
    return dropped


def move_section_start(project: Project, index: int, t: float, duration: float) -> float:
    """Move the boundary at the start of section `index`. Returns the time actually used."""
    ensure_sections(project)
    if index == 0:
        return project.sections[0].start
    lo = project.sections[index - 1].start + MIN_SECTION
    hi = (project.sections[index + 1].start if index + 1 < len(project.sections) else duration) - MIN_SECTION
    t = round(float(np.clip(t, lo, hi)), 3)
    old = lead_in_end(project) if index == 1 else None
    project.sections[index].start = t
    if old is not None:  # the lead-in ends on the first beat: a key beat set there moves with it
        project.beats.key_beats = sorted(t if abs(k - old) <= SAME else k for k in project.beats.key_beats)
    return t


def _clamp(t: float, duration: float) -> float:
    return round(float(np.clip(t, 0.0, max(0.0, duration - MIN_SECTION))), 3)


def add_key_beat(project: Project, t: float, duration: float) -> float:
    """Add a key beat at `t` (one already that close is kept as it is). Returns the time used."""
    t = _clamp(t, duration)
    near = [k for k in key_beats(project) if abs(k - t) <= SAME]
    if near:
        return near[0]
    project.beats.key_beats = sorted([*project.beats.key_beats, t])
    return t


def remove_key_beat(project: Project, t: float) -> bool:
    """Remove the key beat at `t`. The end of a Lead-in section stays one (False): move the boundary instead,
    or remove the lead-in."""
    kept = [k for k in project.beats.key_beats if abs(k - t) > SAME]
    removed = len(kept) < len(project.beats.key_beats)
    project.beats.key_beats = kept
    return removed


def key_beat_near(project: Project, t: float, within: float = SAME) -> int | None:
    """Index (in key_beats order) of the key beat nearest `t`, if one is within `within` seconds."""
    keys = key_beats(project)
    if not keys:
        return None
    i = int(np.argmin([abs(k - t) for k in keys]))
    return i if abs(keys[i] - t) <= within else None


def move_key_beat(project: Project, index: int, new: float, duration: float) -> float:
    """Move key beat number `index` (in key_beats order) to `new`, e.g. to nudge it onto the real beat. It is
    then exact: a Lead-in section's end moves with the first beat and stops snapping to a detected beat.
    Returns the time used."""
    keys = key_beats(project)
    old = keys[index]
    new = _clamp(new, duration)
    end = lead_in_end(project)
    if index == 0 and end is not None and old <= end + SAME:
        new = move_section_start(project, 1, new, duration)
    others = [k for k in project.beats.key_beats if abs(k - old) > SAME and abs(k - new) > SAME]
    project.beats.key_beats = sorted([*others, new])
    return new


def beats_in(tl: Timeline, shot_index: int) -> float:
    """Length of a shot in beats, as its section's grid counts it (fractions for half/quarter-beat cuts)."""
    shot = tl.shots[shot_index]
    return tl.sections[shot.section].grid.count(shot.start, shot.end)


_beats_in = beats_in  # old private name


def pin_shot(project: Project, tl: Timeline, shot_index: int) -> tuple[int, int]:
    """Make shot `shot_index` (and every shot before it in its section) explicit, as currently shown.

    Length and layout are frozen; transitions stay automatic unless set (cycling is by position, so
    pinning doesn't change them).

    Generated shots can't be edited directly because they are recomputed from the section's rules;
    pinning makes them explicit so they can be. Returns
    (section index in project.sections, shot index in that section's `shots`).
    """
    ensure_sections(project)
    shot = tl.shots[shot_index]
    sec_i = tl.sections[shot.section].spec_index
    spec = project.sections[sec_i]
    in_section = [k for k, s in enumerate(tl.shots) if s.section == shot.section]
    for k in in_section:
        s = tl.shots[k]
        if s.spec_index is None:
            count = beats_in(tl, k) or (spec.every or project.beats.every)
            if abs(s.end - tl.sections[shot.section].end) < 1e-6:
                count += 1  # more beats than remain: "to the end of the section", as shown
            layout = None if s.layout == spec.layout else s.layout
            # Slots a section pattern made continue the previous shot keep doing so once pinned.
            slots = [SlotSpec(follow=sl.follow) if sl.follow else SlotSpec() for sl in s.slots]
            if not any(sl.follow for sl in slots):
                slots = []
            # Transitions stay automatic, except a pattern's own (e.g. panel_drop between its swaps).
            trans = s.transition if s.pattern and s.transition and k + 1 < len(tl.shots) \
                and tl.shots[k + 1].pattern == s.pattern else None
            spec.shots.append(ShotSpec(beats=tidy(count), layout=layout, slots=slots, transition=trans))
        if k == shot_index:
            break
    return sec_i, in_section.index(shot_index)


def unpin_shots_from(project: Project, section_index: int, shot_spec_index: int) -> None:
    """Drop explicit shots from `shot_spec_index` on, so the section generates them again."""
    del project.sections[section_index].shots[shot_spec_index:]


def set_slot(shot: ShotSpec, slot_index: int, **changes) -> None:
    """Set fields (clip, start, label, color) of one slot, creating empty slots as needed."""
    while len(shot.slots) <= slot_index:
        shot.slots.append(SlotSpec())
    for key, value in changes.items():
        setattr(shot.slots[slot_index], key, value)


def edit_slot(project: Project, tl: Timeline, shot_index: int, slot_index: int, **changes) -> None:
    """Change fields of one slot of a shot (as set_slot), pinning the shot first.

    A slot showing footage the sequencer picked keeps that clip (and its in-point) once edited, so a change
    to its start, beat sync or sound applies to what's on screen rather than being lost to the next pick.
    Choosing a clip, continuing the previous shot or renaming the slot doesn't keep the pick.
    """
    sec_i, shot_i = pin_shot(project, tl, shot_index)
    spec = project.sections[sec_i].shots[shot_i]
    shown = tl.shots[shot_index].slots
    own = spec.slots[slot_index] if slot_index < len(spec.slots) else None
    picked = shown[slot_index] if slot_index < len(shown) else None
    if (picked is not None and picked.clip is not None and picked.follows is None
            and not {"clip", "follow", "label"} & changes.keys() and not (own and (own.clip or own.follow))):
        set_slot(spec, slot_index, clip=project_path(project, picked.clip), start=round(picked.start, 3))
    set_slot(spec, slot_index, **changes)


def repair_follows(project: Project, registry: Registry, tl: Timeline | None) -> list[str]:
    """Stop slots continuing ("follow") a slot their previous shot no longer has, e.g. after that shot's
    layout changed. Such a slot gets its own clip again. Returns a note for each slot changed.

    The previous shot of a section's first shot is in the section before, which may be generated: `tl`
    (the timeline as last built) says what it is; without one, those shots are left alone.
    """
    def slots_of(layout: str) -> list[str] | None:
        try:
            return list(registry.get("layouts", layout).slots)
        except Exception:
            return None  # unknown layout (a missing plugin): the resolver reports it

    def layout_before_section(i: int) -> str | None:
        """Layout of the shot before section i's first shot: "" for the song's first, None if unknown."""
        if i == 0:
            return ""
        if tl is None:
            return None
        firsts = [k for k, s in enumerate(tl.shots) if tl.sections[s.section].spec_index == i]
        return tl.shots[firsts[0] - 1].layout if firsts and firsts[0] > 0 else None

    notes = []
    for i, spec in enumerate(project.sections):
        for n, shot in enumerate(spec.shots):
            if not any(sl.follow for sl in shot.slots):
                continue
            prev_layout = (spec.shots[n - 1].layout or spec.layout) if n else layout_before_section(i)
            prev = (slots_of(prev_layout) if prev_layout else []) if prev_layout is not None else None
            if prev is None:
                continue
            names = slots_of(shot.layout or spec.layout) or []
            for j, sl in enumerate(shot.slots):
                if sl.follow and sl.follow not in prev:
                    name = names[j] if j < len(names) else str(j + 1)
                    label = shot.label or f"{spec.name} {n + 1}"
                    why = f"the shot before is {prev_layout}" if prev_layout else "it starts the song"
                    notes.append(f"'{label}': slot '{name}' no longer continues '{sl.follow}' ({why})")
                    sl.follow = None
    return notes


def clear_slot(project: Project, tl: Timeline, shot_index: int, slot_index: int | None = None) -> None:
    """Take the clip out of one slot of a shot (or every slot, with `slot_index=None`).

    The slot goes back to being empty: a placeholder in the animatic, sequencer footage in the render.
    Its label, color and sound settings are kept. The shot is pinned first.
    """
    sec_i, shot_i = pin_shot(project, tl, shot_index)
    spec = project.sections[sec_i].shots[shot_i]
    n_slots = len(tl.shots[shot_index].slots) or 1
    for j in range(n_slots) if slot_index is None else [slot_index]:
        set_slot(spec, j, clip=None, start=0.0, sync=None, follow=None)


def footage_needed(tl: Timeline, shot_index: int, slot_index: int | None = None) -> float:
    """Seconds of source footage a clip needs to fill a slot (every slot's maximum when None).

    That is the shot's length plus its outgoing transition, played at normal speed. Beat sync only picks
    a speed (or in-point) the clip has room for, so it never needs more. A speed ramp on the slot plays
    its footage faster or slower, so its time map gives the span instead.
    """
    shot = tl.shots[shot_index]
    slots = shot.slots if slot_index is None else shot.slots[slot_index:slot_index + 1]
    need = [sl.time_map.span(shot.length) if sl.time_map is not None else shot.length for sl in slots]
    return max(need, default=shot.length)


def remove_shot(project: Project, tl: Timeline, shot_index: int) -> int:
    """Delete shot `shot_index`; the shot before it (in the same section) grows to cover its time, or,
    for the first shot of a section, the shot after it starts earlier instead.

    The grown shot keeps its own layout, clips and effects. Growing the previous shot, it takes over the
    removed shot's outgoing transition. Slots of the shot after the gap that continued ("follow") a slot
    the new neighbour doesn't have go back to empty. Returns the timeline index of the grown shot.
    """
    shot = tl.shots[shot_index]
    sec = tl.sections[shot.section]
    in_section = [k for k, s in enumerate(tl.shots) if s.section == shot.section]
    if len(in_section) < 2:
        raise ValueError(f"'{shot.label}' is the only shot in '{sec.name}': delete or move the section instead")
    first = shot_index == in_section[0]
    keep, gone = (shot_index + 1, shot_index) if first else (shot_index - 1, shot_index)
    a, b = sorted((keep, gone))

    beats = beats_in(tl, a) + beats_in(tl, b)
    if abs(tl.shots[b].end - sec.end) < 1e-6:
        beats += 1  # "to the end of the section", as pin_shot does
    sec_i, last_i = pin_shot(project, tl, b)
    shots = project.sections[sec_i].shots
    keep_i, gone_i = (last_i, last_i - 1) if first else (last_i - 1, last_i)
    kept, removed = shots[keep_i], shots[gone_i]
    kept.beats = tidy(beats)
    if not first:
        kept.transition, kept.transition_duration = removed.transition, removed.transition_duration
    del shots[gone_i]

    # The shot now right after the gap must only follow slots its new previous shot has.
    if first:  # the grown shot now comes after whatever preceded the removed one
        after, before = kept, (shot_index - 1 if shot_index > 0 else None)
    else:
        after, before = None, keep
        nxt = tl.shots[b + 1] if b + 1 < len(tl.shots) else None
        if nxt is not None and nxt.spec_index is not None:
            shift = 1 if nxt.section == shot.section else 0  # one explicit shot fewer before it
            nxt_sec = tl.sections[nxt.section].spec_index
            assert nxt_sec is not None  # a pinned shot's section is in the project
            after = project.sections[nxt_sec].shots[nxt.spec_index - shift]
    names = {sl.name for sl in tl.shots[before].slots} if before is not None else set()
    for sl in after.slots if after is not None else []:
        if sl.follow and sl.follow not in names:
            sl.follow = None
    return a


def split_point(project: Project, tl: Timeline, shot_index: int, at: float,
                snap: int | None = None) -> tuple[float, str]:
    """Where a split of shot `shot_index` near time `at` lands: (time, kind).

    By default the nearest downbeat (first beat of a bar, per the section's time signature, counting bars
    from its first beat) strictly inside the shot; if the shot holds none, the nearest beat ("downbeat" or
    "beat"). With `snap` = 1, 2, 3 or 4: the nearest point of that grid (beat, half, third or quarter beat)
    inside the shot, and the kind names it ("beat", "½ beat"...).
    """
    shot = tl.shots[shot_index]
    sec = tl.sections[shot.section]
    gap = 0.02 if snap and snap > 1 else 0.05

    def inside(arr: np.ndarray) -> np.ndarray:
        arr = np.asarray(arr, dtype=float)
        return arr[(arr > shot.start + gap) & (arr < shot.end - gap)]

    if snap:
        options = [(SUBDIVISION_NAMES.get(snap, "beat"), inside(sec.grid.ticks(snap)))]
    else:
        options = [("downbeat", inside(sec.downbeats)), ("beat", inside(sec.beats))]
    for kind, cands in options:
        if len(cands):
            return float(cands[np.argmin(np.abs(cands - at))]), kind
    what = "beat" if not snap or snap == 1 else SUBDIVISION_NAMES.get(snap, "beat")
    raise ValueError(f"This shot has no {what} inside it to split at")


def split_shot(project: Project, tl: Timeline, shot_index: int, at: float,
               snap: int | None = None) -> tuple[float, str]:
    """Cut shot `shot_index` in two at the downbeat (or, with `snap`, the grid point) nearest `at`
    (see split_point).

    Like a razor cut: the second half keeps playing the first half's clips from where they are (its slots
    follow), joined by a plain cut, and takes over the shot's outgoing transition. Assign new clips to
    either half afterwards. Returns (split time, kind).
    """
    t, kind = split_point(project, tl, shot_index, at, snap)
    shot = tl.shots[shot_index]
    sec = tl.sections[shot.section]
    first_beats = sec.grid.count(shot.start, t)
    rest = sec.grid.count(t, shot.end)
    if abs(shot.end - sec.end) < 1e-6:
        rest += 1  # "to the end of the section", as pin_shot does
    sec_i, shot_i = pin_shot(project, tl, shot_index)
    shots = project.sections[sec_i].shots
    spec = shots[shot_i]
    total = spec.beats or (project.sections[sec_i].every or project.beats.every)
    second = copy.deepcopy(spec)
    second.beats = tidy(max(total - first_beats, rest, 1 / 12))
    second.label = None
    second.slots = [SlotSpec(follow=sl.name) for sl in shot.slots]
    spec.beats = first_beats
    spec.transition, spec.transition_duration = "cut", None
    shots.insert(shot_i + 1, second)
    return t, kind


def tap_tempo(taps: list[float]) -> tuple[float, float] | None:
    """BPM and a beat time from tapped times (seconds). Needs at least 4 taps; uses the last 12."""
    taps = sorted(taps)[-12:]
    if len(taps) < 4:
        return None
    intervals = np.diff(taps)
    period = float(np.median(intervals))
    if period <= 0.2 or period > 2.0:
        return None
    # Least-squares fit of tap times to a straight grid gives a steadier phase than the last tap.
    n = np.round((np.array(taps) - taps[0]) / period)
    slope, intercept = np.polyfit(n, taps, 1)
    return round(60.0 / float(slope), 2), round(float(intercept + slope * n[-1]), 3)


TAP_MATCH = 0.04  # a tapped tempo this close (as a fraction) to the detected one means the same tempo


def refine_tapped_tempo(bpm: float, beats: np.ndarray, start: float = 0.0, end: float = np.inf) -> float:
    """A tapped tempo, swapped for the tempo fitted through the detected beats in [start, end) when the two
    agree within TAP_MATCH. A dozen taps are only good to a BPM or so, which drifts a beat every minute or two;
    the detected beats pin it down far closer. A tapped tempo that disagrees (the detector got it wrong) stays."""
    b = np.asarray(beats, dtype=float)
    period = fitted_period(b[(b >= start) & (b < end)])
    if period and abs(60.0 / period - bpm) <= TAP_MATCH * bpm:
        return round(60.0 / period, 3)
    return bpm


@dataclass
class History:
    """Undo/redo of a project's choreography (sections, transition settings, key beats and beat grid)."""

    limit: int = 100
    _undo: list = field(default_factory=list)
    _redo: list = field(default_factory=list)

    @staticmethod
    def _snap(project: Project):
        return copy.deepcopy((project.sections, project.transitions, project.beats.key_beats, project.beats.grid,
                              project.beats.bpm))

    def record(self, project: Project) -> None:
        """Call before every edit."""
        self._undo.append(self._snap(project))
        del self._undo[:-self.limit]
        self._redo.clear()

    def undo(self, project: Project) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snap(project))
        (project.sections, project.transitions, project.beats.key_beats, project.beats.grid,
         project.beats.bpm) = self._undo.pop()
        return True

    def redo(self, project: Project) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snap(project))
        (project.sections, project.transitions, project.beats.key_beats, project.beats.grid,
         project.beats.bpm) = self._redo.pop()
        return True


def project_path(project: Project, path: str | Path) -> str:
    """How to store a path in the project file: relative to the project folder when inside it."""
    p = Path(path).resolve()
    try:
        return p.relative_to(project.base_dir.resolve()).as_posix()
    except ValueError:
        return str(p)


def assign_clips(project: Project, tl: Timeline, shot_index: int, slot_index: int, paths: list[str]) -> None:
    """Put clips into a shot's slots, starting at `slot_index` (several paths fill the following slots).

    The shot is pinned first. Clip in-points start at the clip's trim (from the clip list) or 0.
    """
    sec_i, shot_i = pin_shot(project, tl, shot_index)
    shot = project.sections[sec_i].shots[shot_i]
    trims = {str(project.resolve(c.path)): c.start for c in project.clips}
    n_slots = len(tl.shots[shot_index].slots) or 1
    for offset, path in enumerate(paths):
        j = slot_index + offset
        if j >= n_slots:
            break
        set_slot(shot, j, clip=project_path(project, path), start=trims.get(str(project.resolve(path)), 0.0))


def autofill(project: Project, footage_tl: Timeline, section: int | None = None) -> int:
    """Write the footage the sequencer would pick into every slot that has no clip yet.

    `footage_tl` must be resolved with footage (build_timeline(..., footage=True)). Every shot gets
    pinned, so the result is fully explicit and can then be adjusted shot by shot. With `section` (an
    index into footage_tl.sections), only that section's slots are filled and only its shots pinned;
    the rest of the project is left as it was. Returns how many slots were filled.
    """
    ensure_sections(project)
    tl = footage_tl
    if section is not None and not 0 <= section < len(tl.sections):
        raise ValueError(f"no section {section}")
    # Pin each section once, through its last shot (pin_shot pins everything before it too).
    last_in_section = {}
    for k, shot in enumerate(tl.shots):
        if section is None or shot.section == section:
            last_in_section[shot.section] = k
    for k in last_in_section.values():
        pin_shot(project, tl, k)
    filled = 0
    position: dict[int, int] = {}
    for k, shot in enumerate(tl.shots):
        shot_i = position.get(shot.section, 0)
        position[shot.section] = shot_i + 1
        if section is not None and shot.section != section:
            continue
        spec = project.sections[tl.sections[shot.section].spec_index].shots[shot_i]
        for j, slot in enumerate(shot.slots):
            existing = spec.slots[j] if j < len(spec.slots) else None
            if slot.clip is None or (existing and (existing.clip or existing.color)):
                continue
            set_slot(spec, j, clip=project_path(project, slot.clip), start=round(slot.start, 3))
            filled += 1
    return filled

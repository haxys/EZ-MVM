"""Flatten a resolved timeline into an edit list (see model.py).

Each layout slot becomes a cut on a video track. A slot that continues the previous shot's clip stays on that
clip's track, and when it carries on from the same source frame the two become one longer cut. Slots that start
something new take the lowest free track, so single-panel shots sit on V1 and the panels of a split or triptych
spread over V1, V2, V3. Editors stack tracks rather than tile them, so each multi-panel shot also gets a marker
naming its layout and which track holds which panel.
"""

from __future__ import annotations

import functools
from collections import Counter
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import Callable

from ..choreography import Project
from ..plugins import Panel, Registry
from ..timeline import Slot, Timeline, TimelineShot
from .model import Cut, EditList, Marker, Track

#: Transitions an editor's plain cross-dissolve reproduces. Every other transition is exported as a dissolve.
DISSOLVES = {"fade", "dissolve"}
SHOT_MARKER_COLOR = "#dcc828"  # yellow


@dataclass(frozen=True)
class SongMedia:
    path: Path
    start: float               # seconds into the file where the video's audio window starts


@dataclass(frozen=True)
class IntroMedia:
    path: Path
    duration: float            # seconds on the timeline
    still: bool                # a logo opener (an image), not a clip
    exists: bool = True


def edit_list(project: Project, tl: Timeline, song: SongMedia | None = None, intro: IntroMedia | None = None,
              name: str = "EZ-MVM", registry: Registry | None = None) -> EditList:
    """The timeline as tracks of cuts. `song` and `intro` are the media the project's audio and intro point to,
    looked up by the caller (this module reads no files). With the `registry`, the biggest panel of a multi-panel
    shot goes on the highest track, so what shows full-frame in the editor is the shot's main picture."""
    fps = project.output.fps
    area = _panel_areas(registry, project.output.width, project.output.height)

    def fr(t: float) -> int:
        return round(t * fps)

    offset = fr(intro.duration) if intro else 0
    out = EditList(name, fps, project.output.width, project.output.height, offset + fr(tl.duration))
    video: list[Track] = []
    clip_sound: dict[int, Track] = {}  # video track index -> the track with that track's clips' own sound

    def vtrack(i: int) -> Track:
        while len(video) <= i:
            video.append(Track(f"V{len(video) + 1}", "video"))
        return video[i]

    def atrack(i: int) -> Track:
        return clip_sound.setdefault(i, Track(f"Clip sound (V{i + 1})", "audio"))

    if intro:
        vtrack(0).cuts.append(Cut(0, offset, intro.path if intro.exists else None, name=intro.path.name,
                                  color=None if intro.exists else "#444444", still=intro.still))

    prev_track: dict[int, int] = {}   # previous shot's slot index -> its track
    prev_cut: dict[int, Cut] = {}     # track -> the cut the previous shot left there
    prev_sound: dict[int, Cut] = {}
    multi: list[TimelineShot] = []
    ramps = 0
    swapped: Counter[str] = Counter()
    fx: Counter[str] = Counter()

    for k, shot in enumerate(tl.shots):
        a, b = offset + fr(shot.start), offset + fr(shot.end)
        if b <= a:
            continue
        before = tl.shots[k - 1] if k else None
        dissolve = 0
        if before is not None and before.transition not in (None, "cut") and before.transition_duration > 0:
            dissolve = fr(before.transition_duration)
            if before.transition not in DISSOLVES:
                swapped[before.transition] += 1

        tracks = _assign_tracks(shot.slots, prev_track, [area(shot.layout, j) for j in range(len(shot.slots))])
        now_cut: dict[int, Cut] = {}
        now_sound: dict[int, Cut] = {}
        for j, slot in enumerate(shot.slots):
            t = tracks[j]
            cut = _cut(slot, a, b - a, fps)
            ramps += slot.time_map is not None
            now_cut[t] = _place(vtrack(t), cut, prev_cut.get(t), slot.follows is not None, dissolve)
            if slot.audio and slot.clip is not None and slot.volume > 0:
                sound = Cut(cut.start, cut.frames, cut.source, cut.in_frame, cut.rate, cut.name)
                now_sound[t] = _place(atrack(t), sound, prev_sound.get(t), slot.follows is not None, dissolve)
        prev_track = tracks
        prev_cut, prev_sound = now_cut, now_sound

        if shot.layout != "single" or len(shot.slots) > 1:
            multi.append(shot)
            panels = ", ".join(f"{slot.name or f'slot {j + 1}'} = {_slot_name(slot)} on V{tracks[j] + 1}"
                               for j, slot in enumerate(shot.slots))
            out.markers.append(Marker(a, f"{shot.layout}: {panels}", "shot", SHOT_MARKER_COLOR))
        for e in shot.effects:
            fx[e.type] += 1

    for sec in tl.sections:
        out.markers.append(Marker(offset + fr(sec.start), sec.name, "section", sec.color))
    out.markers.sort(key=lambda m: (m.frame, m.kind != "section"))

    audio: list[Track] = []
    if song is not None:
        audio.append(Track("Song", "audio", [Cut(offset, fr(tl.duration), song.path, fr(song.start),
                                                 name=song.path.name)]))
    audio += [clip_sound[i] for i in sorted(clip_sound)]
    out.video, out.audio = video, audio
    out.dropped = _dropped(project, intro, multi, ramps, swapped, fx)
    return out


def _panel_areas(registry: Registry | None, width: int, height: int) -> Callable[[str, int], tuple[int, int]]:
    """(layout, slot) -> how prominent the slot is: (pixels it covers, closeness to the frame's centre)."""
    @functools.lru_cache(maxsize=None)
    def panels(layout: str) -> tuple[Panel, ...]:
        if registry is None:
            return ()
        try:
            return tuple(registry.create("layouts", layout).panels(width, height))
        except Exception:  # an unknown layout: keep slot order
            return ()
    def weight(layout: str, slot: int) -> tuple[int, int]:
        mine = [p for p in panels(layout) if p.slot == slot]
        off = min((abs(2 * p.x + p.w - width) + abs(2 * p.y + p.h - height) for p in mine), default=0)
        return sum(p.w * p.h for p in mine), -off
    return weight


def _assign_tracks(slots: list[Slot], prev_track: dict[int, int], areas: list[tuple[int, int]]) -> dict[int, int]:
    """Track per slot: a continued clip keeps its track; the rest take the lowest free one, least prominent panel
    first, so the biggest (or most central) ends up on top."""
    taken: set[int] = set()
    tracks: dict[int, int] = {}
    for j in sorted(range(len(slots)), key=lambda j: (slots[j].follows is None, areas[j], j)):
        f = slots[j].follows
        t = prev_track.get(f) if f is not None else None
        if t is None or t in taken:
            t = next(i for i in count() if i not in taken)
        taken.add(t)
        tracks[j] = t
    return tracks


def _cut(slot: Slot, start: int, frames: int, fps: int) -> Cut:
    if slot.clip is None:
        return Cut(start, frames, None, name=slot.label, color=slot.color)
    if slot.time_map is not None:  # a speed ramp: editors get its average speed
        tm = slot.time_map
        span = frames / fps
        rate = tm.span(span) / span if span > 0 else 1.0
        return Cut(start, frames, slot.clip, round(tm.start * fps), rate, slot.clip.name)
    return Cut(start, frames, slot.clip, round(slot.start * fps), slot.rate or 1.0, slot.clip.name)


def _place(track: Track, cut: Cut, prev: Cut | None, follows: bool, dissolve: int) -> Cut:
    """Add `cut` to `track`, or lengthen `prev` when `cut` simply carries on from it. Returns the cut in place."""
    touching = prev is not None and prev.end == cut.start
    if follows and touching and prev is not None and _continues(prev, cut):
        prev.frames += cut.frames
        return prev
    if touching and not follows:
        cut.dissolve = min(dissolve, cut.frames)
    track.cuts.append(cut)
    return cut


def _continues(prev: Cut, cut: Cut) -> bool:
    if prev.source != cut.source or abs(prev.rate - cut.rate) > 1e-3:
        return False
    if cut.source is None:
        return prev.name == cut.name
    return abs(prev.in_frame + round(prev.frames * prev.rate) - cut.in_frame) <= 1


def _slot_name(slot: Slot) -> str:
    return slot.clip.name if slot.clip is not None else f"[{slot.label}]"


def _dropped(project: Project, intro: IntroMedia | None, multi: list[TimelineShot], ramps: int,
             swapped: Counter[str], fx: Counter[str]) -> list[str]:
    notes = []
    if multi:
        names = ", ".join(sorted({s.layout for s in multi}))
        notes.append(f"{len(multi)} multi-panel shots ({names}): each panel is a full-frame clip on its own track, "
                     "so the top one covers the rest. Their markers say which panel is on which track; position "
                     "and crop them in the editor.")
    if swapped:
        names = ", ".join(f"{n} ×{c}" for n, c in swapped.most_common())
        notes.append(f"Transitions other than fades became plain cross-dissolves: {names}.")
    if ramps:
        notes.append(f"{ramps} retimed shots (speed ramps, beat warps) were exported at their average speed.")
    if fx:
        names = ", ".join(f"{n} ×{c}" for n, c in fx.most_common())
        notes.append(f"Shot effects are not exported: {names}.")
    if project.overlays:
        notes.append(f"Overlays are not exported ({', '.join(o.type for o in project.overlays)}).")
    if project.credits and project.credits.lines:
        notes.append("Credits are not exported.")
    if intro and intro.still:
        notes.append("The logo opener is the bare image: add its fades and background in the editor.")
    if project.audio.fade_out > 0:
        notes.append(f"The song's {project.audio.fade_out:g} s fade-out is not exported.")
    levels = [s.volume for sec in project.sections for sh in sec.shots for s in sh.slots
              if s.audio and s.volume not in (None, 1.0)]
    if levels or project.audio.duck < 1.0:
        notes.append("Clip sound levels and ducking the song under clip sound are not exported.")
    return notes

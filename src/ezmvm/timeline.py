"""Resolves a project into a concrete timeline: sections, their beat grids, shots, slots and transitions.

The timeline is the single source of truth for both the final render and the animatic. A project can
choreograph it explicitly (`[[sections]]` with `[[sections.shots]]`), leave it to the generator (cut
every N beats, footage from the sequencer), or mix the two: explicit shots first, generated ones fill
the rest of each section. A project with no sections behaves as one section covering the whole song.
"""

from __future__ import annotations

import colorsys
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import numpy as np

from .config import EffectSpec, Project, SectionSpec, ShotSpec, SlotSpec, VarietySettings, effective_variety
from .grid import BeatGrid, Meter, section_meter
from .media import probe
from .plugins import Layout, Registry, Segment, SourceClip, TimeMap
from .plugins.base import visible_columns

# Distinct, readable section colors (used when a section doesn't set one).
SECTION_COLORS = ["#3b6fd8", "#d8553b", "#2f9e6a", "#9b4fd1", "#d1a12f", "#2a9fb0", "#c8487e", "#6b7a2a"]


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
    meter: Meter = field(default_factory=Meter)  # time signature; bars count from the first beat

    @property
    def grid(self) -> BeatGrid:
        return BeatGrid(self.beats)

    @property
    def downbeats(self) -> np.ndarray:
        """The first beat of each bar."""
        return self.grid.downbeats(self.meter.beats_per_bar)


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


# ----------------------------------------------------------------------------- helpers
def shade(hex_color: str, k: int) -> str:
    """Alternate lighter/darker variants of a color so consecutive placeholder shots are distinct."""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return hex_color  # a named FFmpeg color: use as is
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    light = min(0.8, max(0.2, light + (0.12 if k % 2 else -0.06) + 0.04 * ((k // 2) % 3 - 1)))
    r, g, b = colorsys.hls_to_rgb(hue, light, sat)
    return "#{:02x}{:02x}{:02x}".format(*(round(c * 255) for c in (r, g, b)))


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


def choose_cuts(beats: np.ndarray, start: float, end: float, every: int, offset: int,
                min_shot: float) -> list[float]:
    """Cut on every Nth beat, never closer than `min_shot` seconds. Includes both ends."""
    cuts = [start]
    for b in beats[offset::every]:
        b = float(b)
        if b - cuts[-1] >= min_shot - 0.03 and end - b >= min_shot - 0.03:
            cuts.append(b)
    cuts.append(end)
    return cuts


def source_clips(project: Project) -> list[SourceClip]:
    out = []
    for c in project.clips:
        path = project.resolve(c.path)
        if not path.exists():
            continue  # animatics run without footage
        info = probe(path)
        if not info.has_video:
            raise ValueError(f"{c.path} has no video stream")
        end = c.end if c.end is not None else (info.duration or 0.0)
        if info.duration is not None:
            end = min(end, info.duration)
        if end - c.start <= 0:
            raise ValueError(f"Clip {c.path} has no usable footage between {c.start}s and {end}s")
        out.append(SourceClip(path, float(c.start), float(end)))
    return out


def _columns(layout: str, registry: Registry) -> int:
    return len(registry.create("layouts", layout).panels(1920, 1080))


def auto_layout_transition(old: str, new: str, registry: Registry, follows: bool = False) -> str:
    """A sensible transition for a change of layout.

    With `follows` (the new shot continues a clip), the new clips drop into the panels that change while
    the continued clip stays where it is on screen. Moving seams (squeeze_in/out, seam_shift) keep a
    continued clip still too, so they remain a good explicit choice when it stays on its side of the frame.
    """
    if follows:
        return "panel_drop"
    a, b = _columns(old, registry), _columns(new, registry)
    if a == b == 2:
        seam = lambda name: visible_columns(registry.create("layouts", name).panels(1920, 1080), 1920)[-1][0]
        return "split_slide" if seam(old) == seam(new) else "seam_shift"
    return {(3, 1): "center_expand", (1, 3): "columns_in", (2, 3): "squeeze_in", (3, 2): "squeeze_out",
            (2, 1): "split_open", (1, 2): "split_close", (2, 2): "split_slide"}.get((a, b), "column_cascade")


# ----------------------------------------------------------------------------- resolution
@dataclass
class _Draft:
    start: float
    end: float
    section: int
    layout: str
    spec_slots: list[SlotSpec]
    transition: str | None
    transition_duration: float | None
    label: str
    spec_index: int | None = None
    effects: list[EffectSpec] = field(default_factory=list)


def _beats_after(beats: np.ndarray, t: float) -> np.ndarray:
    """Beats strictly after t (a beat landing right on t counts as 'now', not 'next')."""
    return beats[beats > t + 0.05]


def _plan_section(i: int, spec: SectionSpec, sec: TimelineSection, project: Project,
                  variety: VarietySettings | None = None, rng: random.Random | None = None) -> list[_Draft]:
    """Cut one section into shots: explicit shots first, generated shots for whatever is left.

    A shot that is N beats long ends on the Nth beat after it starts, so a section that begins on a
    downbeat with `every = 4` cuts on beats 5, 9, 13, ... (counting the first beat as 1). Explicit shots
    may be fractional (2.5 beats): the cut lands that far along the beat grid, between two beats.
    """
    every = spec.every or project.beats.every
    min_shot = project.beats.min_shot
    drafts: list[_Draft] = []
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
        drafts.append(_Draft(pos, end, i, shot.layout or spec.layout, shot.slots, shot.transition,
                             shot.transition_duration, shot.label or f"{spec.name} {n + 1}", n, list(effects)))
        pos = end

    if pos < sec.end - 1e-6:
        ahead = _beats_after(sec.beats, pos)
        offset = project.beats.offset if not drafts and i == 0 else 0
        if variety is not None and (variety.lengths or variety.syncopation or variety.swing):
            cuts = variety_cuts(sec, pos, len(sec.beats) - len(ahead), every, offset, min_shot, variety, rng)
        else:
            cuts = choose_cuts(ahead[every - 1:], pos, sec.end, every, offset, min_shot)
        for a, b in zip(cuts, cuts[1:]):
            drafts.append(_Draft(a, b, i, spec.layout, [], None, None, f"{spec.name} {len(drafts) + 1}",
                                 None, list(spec.effects or [])))
    return drafts


def section_rng(project: Project, key: str, purpose: str) -> random.Random:
    """A seeded rng for one section and one kind of pick. Keyed by section name (see section_keys), not
    position, so adding or moving another section leaves this one alone. A string seed hashes the same on
    every run and machine; no seed means seed 0."""
    return random.Random(f"{project.sequencer.seed or 0}:{purpose}:{key}")


def section_keys(names: Sequence[str]) -> list[str]:
    """'Chorus', 'Chorus#2', ...: a section's name plus which repeat of that name it is."""
    seen: dict[str, int] = {}
    out = []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n}#{seen[n]}")
    return out


SPLIT_CHANCE = (0.5, 0.3)  # chance a stretch of beats is split, by depth: longer shots stay more common


def _split(n: int, rng: random.Random, depth: int = 0) -> list[int]:
    """Break n beats into shot lengths that add up to n, e.g. 4 -> [4], [2, 2], [2, 1, 1], [1, 1, 2]."""
    if n < 2 or depth >= len(SPLIT_CHANCE) or rng.random() >= SPLIT_CHANCE[depth]:
        return [n]
    a = n // 2 if n % 2 == 0 else rng.choice((n // 2, n - n // 2))  # 5 -> 2+3 or 3+2
    return _split(a, rng, depth + 1) + _split(n - a, rng, depth + 1)


SYNCOPATE_CHANCE = 0.3  # per unit: anticipate its closing cut, or (4-beat units) play 3+3+2
PHRASE_UNITS = 4        # every 4th unit boundary is a phrase boundary and always cuts on the beat


def variety_cuts(sec: TimelineSection, pos: float, first: int, every: int, offset: int, min_shot: float,
                 var: VarietySettings, rng: random.Random) -> list[float]:
    """Cut times from `pos` to the section end when shot lengths, syncopation or swing are on.

    The plain grid cuts every `every` beats (a "unit", usually a bar); unit boundaries stay put, so the
    edit still lands on the phrase. Inside a unit, `lengths` splits it into shorter shots (2+1+1, 2+2...).
    `syncopation` sometimes moves a unit's closing cut half a beat early (a push into the next bar; a third
    of a beat in 6/8) or, for a 4-beat unit, cuts it 1½+1½+1 (the 3+3+2 rhythm). Every fourth boundary
    (a phrase) is never moved. `swing` moves cuts that fall on the off-beat to `swing_amount` of the beat.
    Cuts closer than `min_shot` seconds are dropped, like the plain grid. `first` is the index of the first
    beat after `pos`.
    """
    grid = sec.grid
    last = len(sec.beats) - 1
    division = sec.meter.division if sec.meter else 2
    step = 1 / division
    marks: list[float] = []  # beat positions to cut at
    a = grid.position(pos)
    m = 1
    while True:
        b = first - 1 + offset + every * m
        if b > last + 1e-6:
            break
        unit = b - a
        whole = round(unit)
        parts: list[float]
        if var.syncopation and division == 2 and abs(unit - 4) < 1e-6 and rng.random() < SYNCOPATE_CHANCE / 2:
            parts = [1.5, 1.5, 1.0]
        elif var.lengths and abs(unit - whole) < 1e-6:
            parts = list(_split(whole, rng))
        else:
            parts = [unit]
        t = a
        for p in parts[:-1]:
            t += p
            marks.append(t)
        end = float(b)
        if var.syncopation and m % PHRASE_UNITS and rng.random() < SYNCOPATE_CHANCE and parts[-1] > step:
            end -= step  # push: cut just ahead of the bar line
        marks.append(end)
        a = float(b)
        m += 1
    if var.swing and division == 2:
        marks = [math.floor(x) + var.swing_amount if abs(x - math.floor(x) - 0.5) < 1e-6 else x for x in marks]
    cuts = [pos]
    for x in marks:
        t = grid.time_at(x)
        if t - cuts[-1] >= min_shot - 0.03 and sec.end - t >= min_shot - 0.03:
            cuts.append(t)
    cuts.append(sec.end)
    return cuts


PATTERNS = ("alternate",)
PATTERN_TRANSITIONS = ["panel_drop"]  # default for a pattern section that sets no transitions


def _apply_patterns(drafts: list[_Draft], specs: Sequence[SectionSpec], registry: Registry) -> None:
    """Fill the slots of generated shots in sections with a `pattern`.

    "alternate": each generated shot keeps the previous shot's middle slots playing (they follow) and
    swaps one outer slot for new footage, alternating first slot, last slot, first slot... A shot that
    starts the section, or follows a different layout, starts fresh.
    """
    swaps: dict[int, int] = {}
    for k, d in enumerate(drafts):
        spec = specs[d.section]
        if not spec.pattern:
            continue
        if spec.pattern not in PATTERNS:
            raise ValueError(f"Section '{spec.name}': unknown pattern '{spec.pattern}' (try: {', '.join(PATTERNS)})")
        if d.spec_index is not None or k == 0:
            continue
        prev = drafts[k - 1]
        names = registry.get("layouts", d.layout).slots
        if prev.section != d.section or prev.layout != d.layout or len(names) < 2:
            continue
        n = swaps.get(d.section, 0)
        swaps[d.section] = n + 1
        side = 0 if n % 2 == 0 else len(names) - 1
        d.spec_slots = [SlotSpec() if j == side else SlotSpec(follow=name) for j, name in enumerate(names)]


def build_timeline(project: Project, detected: np.ndarray, duration: float, registry: Registry,
                   footage: bool = True) -> Timeline:
    """Resolve the project into a Timeline.

    `footage=False` (animatics) keeps every slot a placeholder unless it names an existing clip.
    """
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

    keys = section_keys([sec.name for sec in sections])
    varieties = [effective_variety(project, spec if project.sections else None) for spec in kept_specs]
    drafts: list[_Draft] = []
    for i, (spec, sec) in enumerate(zip(kept_specs, sections)):
        drafts += _plan_section(i, spec, sec, project, varieties[i], section_rng(project, keys[i], "cuts"))
    _apply_patterns(drafts, kept_specs, registry)

    # Transitions: explicit per shot, else from the section's pool (or the global one).
    rng = random.Random(project.transitions.seed)
    trans_rngs: dict[int, random.Random] = {}  # Variety "transitions": one seeded rng per section
    names: list[str | None] = []
    lc_count = 0
    layout_change_at: set[int] = set()
    for k, d in enumerate(drafts[:-1]):
        if d.transition:
            names.append(d.transition)
            continue
        nxt = drafts[k + 1]
        if nxt.layout != d.layout and project.transitions.layout_change != []:
            layout_change_at.add(k)
            if project.transitions.layout_change:
                names.append(project.transitions.layout_change[lc_count % len(project.transitions.layout_change)])
                lc_count += 1
            else:
                follows = any(sp.follow for sp in nxt.spec_slots)
                names.append(auto_layout_transition(d.layout, nxt.layout, registry, follows))
            continue
        spec = kept_specs[d.section]
        swap = spec.pattern and nxt.section == d.section and nxt.spec_index is None
        pool = spec.transitions or (PATTERN_TRANSITIONS if swap else None) or project.transitions.pool or ["cut"]
        if varieties[d.section].transitions:
            if d.section not in trans_rngs:
                trans_rngs[d.section] = section_rng(project, keys[d.section], "transitions")
            names.append(trans_rngs[d.section].choice(pool))
        elif project.transitions.mode == "random":
            names.append(rng.choice(pool))
        elif project.transitions.mode == "cycle":
            # Cycle by position in the section, so pinning earlier shots doesn't reshuffle later ones.
            c = sum(1 for e in drafts[:k] if e.section == d.section)
            names.append(pool[c % len(pool)])
        else:
            raise ValueError("transitions.mode must be 'cycle' or 'random'")
    names.append(None)

    shots: list[TimelineShot] = []
    for k, d in enumerate(drafts):
        name = names[k]
        dur = 0.0
        if name:
            cls = registry.get("transitions", name)
            if cls.uses_duration:
                default = (project.transitions.layout_change_duration if k in layout_change_at
                           else project.transitions.duration)
                want = d.transition_duration if d.transition_duration is not None else default
                limit = 0.5 * min(d.end - d.start, drafts[k + 1].end - drafts[k + 1].start)
                dur = round(min(want, limit), 3)
        registry.get("layouts", d.layout)  # fail early on typos
        for e in d.effects:
            registry.get("effects", e.type)  # fail early on typos
        shots.append(TimelineShot(d.start, d.end, d.section, d.layout, [], name, dur, d.label, d.spec_index,
                                  list(d.effects)))

    follows = _fill_slots(project, drafts, shots, sections, registry, footage, varieties, keys)
    tl = Timeline(duration, sections, shots)
    from .clipsync import sync_timeline
    sync_timeline(project, tl)
    from .effects import apply_time_effects
    apply_time_effects(project, tl, registry)  # after sync: a speed ramp sets its own in-point
    _resolve_follows(tl, follows)  # last: a slot continuing a ramped one picks up where the ramp ends
    return tl


def _resolve_follows(tl: Timeline, follows: list[tuple[int, int, SlotSpec]]) -> None:
    """Continue followed slots, in shot order so chains of follows work, after beat sync has run."""
    for k, j, spec in follows:
        prev_shot, slot = tl.shots[k - 1], tl.shots[k].slots[j]
        prev = prev_shot.slots[slot.follows]
        slot.clip, slot.rate, slot.color = prev.clip, prev.rate, spec.color or prev.color
        slot.label = spec.label or prev.label
        # The new shot starts at the old shot's cut; the old footage under the transition overlaps it.
        if prev.time_map is not None and prev.clip:
            # After a speed ramp, keep going at the ramp's final speed (usually still slow motion).
            last = prev.time_map.segments[-1]
            slot.start = prev.time_map.source_at(prev_shot.end - prev_shot.start)
            slot.time_map = TimeMap((Segment(0.0, round(slot.start, 4), last.speed),), smooth=prev.time_map.smooth)
        else:
            slot.time_map = None
            slot.start = prev.start + prev.rate * (prev_shot.end - prev_shot.start) if prev.clip else 0.0
        slot.audio = prev.audio if spec.audio is None else bool(spec.audio)
        slot.volume = spec.volume if spec.volume is not None else prev.volume


def _fill_slots(project: Project, drafts: Sequence[_Draft], shots: list[TimelineShot],
                sections: list[TimelineSection], registry: Registry, footage: bool,
                varieties: Sequence[VarietySettings], keys: Sequence[str]) -> list[tuple[int, int, SlotSpec]]:
    """Give every slot either explicit content, sequencer-picked footage, or a placeholder.

    Returns the slots that follow a slot of the previous shot, as (shot index, slot index, spec); they
    are filled in by _resolve_follows once the slots they follow are final.
    """
    clips = source_clips(project) if footage else []
    needs: list[tuple[int, int]] = []  # (shot index, slot index) to fill from the sequencer
    follows: list[tuple[int, int, SlotSpec]] = []
    for k, (d, shot) in enumerate(zip(drafts, shots)):
        layout = registry.get("layouts", d.layout)
        names = layout.slots
        color = shade(sections[d.section].color, k)
        for j, slot_name in enumerate(names):
            spec = d.spec_slots[j] if j < len(d.spec_slots) else SlotSpec()
            if spec.follow:
                prev_names = registry.get("layouts", drafts[k - 1].layout).slots if k else []
                if spec.follow not in prev_names:
                    where = (f"the previous shot ({drafts[k - 1].layout}) has slots {', '.join(prev_names)}"
                             if k else "it is the first shot")
                    raise ValueError(f"Shot '{d.label}': slot '{slot_name}' follows '{spec.follow}', but {where}")
                shot.slots.append(Slot(None, 0.0, "", "", sync=False, follows=prev_names.index(spec.follow),
                                       name=slot_name, follow=spec.follow))
                follows.append((k, j, spec))
                continue
            label = spec.label or (d.label if len(names) == 1 else f"{d.label} · {slot_name}")
            path = project.resolve(spec.clip) if spec.clip else None
            if path is not None and not path.exists():
                if footage:
                    raise FileNotFoundError(f"Clip not found: {spec.clip}")
                label, path = spec.label or Path(spec.clip).name, None
            shot.slots.append(Slot(path, spec.start, label, spec.color or shade(color, j), sync=spec.sync is not False,
                                   audio=bool(spec.audio),
                                   volume=spec.volume if spec.volume is not None else 1.0, name=slot_name))
            # Labels are choreography notes; only an explicit color keeps a slot a color field.
            if path is None and not spec.color and clips:
                needs.append((k, j))

    if needs:
        fallback = registry.create("sequencers", project.sequencer.name, **project.sequencer.options)
        varied = registry.create("sequencers", "varied")
        rng = random.Random(project.sequencer.seed)

        def sequencer_for(sec: int):
            return varied if varieties[sec].clips else fallback

        # Match footage to slot shape: vertical clips fill tall slots (triptych columns), widescreen
        # clips fill wide ones. A group with no matching clips falls back to all clips.
        W, H = project.output.width, project.output.height
        groups: dict[tuple[int, str], list[tuple[int, int]]] = {}
        for k, j in needs:
            panels = [pn for pn in registry.create("layouts", shots[k].layout).panels(W, H) if pn.slot == j]
            shape = clip_shape(panels[0].w, panels[0].h) if panels else "horizontal"
            sec = shots[k].section
            groups.setdefault((sec if getattr(sequencer_for(sec), "per_section", False) else -1, shape),
                              []).append((k, j))
        for (sec, shape), group in groups.items():
            pool = [c for c in clips if clip_shape_of(c.path) == shape] or clips
            sequencer = sequencer_for(sec) if sec >= 0 else fallback
            if sec >= 0:  # planned on its own: edits elsewhere never re-roll this section's footage
                rng = section_rng(project, keys[sec], f"clips:{shape}")
            picked = sequencer.plan(pool, [shots[k].length for k, _ in group], rng)
            if len(picked) != len(group):
                raise RuntimeError(f"Sequencer '{sequencer.name}' returned {len(picked)} shots, "
                                   f"expected {len(group)}")
            for (k, j), pick in zip(group, picked):
                slot = shots[k].slots[j]
                slot.clip, slot.start, slot.label = pick.path, pick.start, pick.path.name
    return follows


def clip_shape(w: float, h: float) -> str:
    ratio = w / h
    return "square" if 0.95 <= ratio <= 1.05 else ("vertical" if ratio < 1 else "horizontal")


def clip_shape_of(path: Path) -> str:
    return probe(path).orientation or "horizontal"


def _slot_text(s: Slot) -> str:
    cont = "..." if s.follows is not None else ""
    if s.clip is None:
        return f"{cont}[{s.label}]"
    text = f"{cont}{s.clip.name}@{s.start:.2f}"
    if s.beat_hits:
        text += f" ♪{s.beat_hits}"
    if s.time_map is not None:
        from .effects import describe_map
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
        for shot in (s for s in tl.shots if s.section == si):
            content = " | ".join(_slot_text(s) for s in shot.slots)
            trans = f"-> {shot.transition} {shot.transition_duration:.2f}s" if shot.transition else ""
            fx = f"  fx: {', '.join(e.type for e in shot.effects)}" if shot.effects else ""
            lines.append(f"   {shot.start:7.2f}s  {shot.end - shot.start:5.2f}s  {shot.layout:<16} {content}  {trans}{fx}")
    return "\n".join(lines)

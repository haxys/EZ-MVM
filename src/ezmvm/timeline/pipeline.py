"""The resolver as an explicit pipeline: named stages that each read and extend one Resolution.

Each stage does one job and records its result on the Resolution, so a test (or a tool such as a
"why did this shot get this clip?" view) can stop after any stage and inspect what it produced. The order
matters and is part of the contract: see STAGES.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable, Sequence

import numpy as np

from ..autofill.casting import cast_slots
from ..autofill.draft import ShotDraft
from ..autofill.pattern_fill import PatternFill
from ..autofill.planning import plan_section
from ..autofill.section_patterns import apply_section_patterns
from ..autofill.seeding import section_keys, section_rng
from ..autofill.transitions import TransitionPicker
from ..choreography import Project, SectionSpec, SlotSpec, VarietySettings, effective_variety
from ..clipsync import sync_timeline
from ..effects import apply_time_effects
from ..footage import FootageCatalog
from ..plugins import Registry
from .fit import mark_misfits
from .follows import resolve_follows
from .model import Timeline, TimelineSection, TimelineShot
from .sections import resolve_sections


@dataclass
class Resolution:
    """Everything the resolver knows so far. Inputs first; each stage fills in the fields after them."""

    project: Project
    detected: np.ndarray
    duration: float
    registry: Registry
    footage: bool
    catalog: FootageCatalog
    # sections
    specs: list[SectionSpec] = field(default_factory=list)
    sections: list[TimelineSection] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    varieties: list[VarietySettings] = field(default_factory=list)
    # plan, section patterns
    drafts: list[ShotDraft] = field(default_factory=list)
    # shots (transitions chosen, names checked)
    shots: list[TimelineShot] = field(default_factory=list)
    # cast
    follows: list[tuple[int, int, SlotSpec]] = field(default_factory=list)
    timeline: Timeline | None = None

    def rng(self, section: int, purpose: str) -> random.Random:
        return section_rng(self.project, self.keys[section], purpose)

    @property
    def built(self) -> Timeline:
        """The timeline, for the stages after `cast`."""
        if self.timeline is None:
            raise RuntimeError("The resolver's cast stage has not run yet")
        return self.timeline


Stage = Callable[[Resolution], None]


def find_sections(r: Resolution) -> None:
    """Section bounds, beat grids, per-section seeds and the variety each section uses."""
    r.specs, r.sections = resolve_sections(r.project, r.detected, r.duration)
    r.keys = section_keys([sec.name for sec in r.sections])
    r.varieties = [effective_variety(r.project, spec if r.project.sections else None) for spec in r.specs]


def plan_shots(r: Resolution) -> None:
    """Explicit shots first, then auto-fill closes the gaps in each section."""
    patterns: PatternFill | None = None
    for i, (spec, sec) in enumerate(zip(r.specs, r.sections)):
        if r.varieties[i].layouts and patterns is None:
            patterns = PatternFill(r.project, r.registry, r.catalog)  # loads patterns and probes clips once
        r.drafts += plan_section(i, spec, sec, r.project, r.varieties[i], r.rng(i, "cuts"), patterns)


def section_patterns(r: Resolution) -> None:
    """Whole-section patterns (e.g. a split-screen build) rewrite the planned shots."""
    apply_section_patterns(r.drafts, r.specs, r.registry)


def choose_transitions(r: Resolution) -> None:
    """Turn drafts into shots with their transitions; fail early on unknown layout or effect names."""
    beats = np.concatenate([sec.beats for sec in r.sections]) if r.sections else np.array([])
    picker = TransitionPicker(r.project, r.specs, r.varieties, r.keys, r.registry, beats)
    names = picker.names(r.drafts)
    for k, d in enumerate(r.drafts):
        dur = picker.duration(k, names[k], r.drafts)
        r.registry.get("layouts", d.layout)
        for e in d.effects:
            r.registry.get("effects", e.type)
        r.shots.append(TimelineShot(d.start, d.end, d.section, d.layout, [], names[k], dur, d.label, d.spec_index,
                                    list(d.effects), d.pattern))


def cast(r: Resolution) -> None:
    """Every slot gets explicit content, sequencer footage or a placeholder; the timeline exists from here on."""
    r.follows = cast_slots(r.project, r.drafts, r.shots, r.sections, r.registry, r.footage, r.varieties, r.keys,
                           r.catalog)
    r.timeline = Timeline(r.duration, r.sections, r.shots)


def clip_sync(r: Resolution) -> None:
    """Move in-points so a clip's own visual beats land on the music."""
    sync_timeline(r.project, r.built, catalog=r.catalog)


def time_effects(r: Resolution) -> None:
    """Speed ramps and other retiming effects. After clip sync: a ramp sets its own in-point."""
    apply_time_effects(r.project, r.built, r.registry, r.catalog)


def follows(r: Resolution) -> None:
    """Continued clips. Last: a slot continuing a ramped one picks up where the ramp ends."""
    resolve_follows(r.built, r.follows)


def fit(r: Resolution) -> None:
    """Mark slots whose clip can't fill its panel (a vertical clip in a square or wide one) as invalid."""
    mark_misfits(r.built, r.registry, r.catalog, r.project.output.width, r.project.output.height)


STAGES: tuple[tuple[str, Stage], ...] = (
    ("sections", find_sections),
    ("plan", plan_shots),
    ("section patterns", section_patterns),
    ("transitions", choose_transitions),
    ("cast", cast),
    ("clip sync", clip_sync),
    ("time effects", time_effects),
    ("follows", follows),
    ("fit", fit),
)


def run(r: Resolution, stages: Sequence[tuple[str, Stage]] = STAGES, until: str | None = None) -> Resolution:
    """Run `stages` in order on `r`, stopping after the stage named `until` (default: run them all)."""
    if until is not None and until not in {name for name, _ in stages}:
        raise ValueError(f"no resolver stage named {until!r}; stages are {[name for name, _ in stages]}")
    for name, stage in stages:
        stage(r)
        if name == until:
            break
    return r

"""Resolving a project into a Timeline, step by step."""

from __future__ import annotations

import numpy as np

from ..autofill.casting import cast_slots
from ..autofill.draft import ShotDraft
from ..autofill.pattern_fill import PatternFill
from ..autofill.planning import plan_section
from ..autofill.section_patterns import apply_section_patterns
from ..autofill.seeding import section_keys, section_rng
from ..autofill.transitions import TransitionPicker
from ..choreography import Project, effective_variety
from ..footage import FootageCatalog
from ..plugins import Registry
from ..wiring import default_catalog
from .follows import resolve_follows
from .model import Timeline, TimelineShot
from .sections import resolve_sections


def build_timeline(project: Project, detected: np.ndarray, duration: float, registry: Registry,
                   footage: bool = True, catalog: FootageCatalog | None = None) -> Timeline:
    """Resolve the project into a Timeline.

    `footage=False` (animatics) keeps every slot a placeholder unless it names an existing clip.
    `catalog` answers what the timeline needs to know about clip files (default: probe the files on disk).
    """
    catalog = catalog or default_catalog()
    specs, sections = resolve_sections(project, detected, duration)
    keys = section_keys([sec.name for sec in sections])
    varieties = [effective_variety(project, spec if project.sections else None) for spec in specs]

    drafts: list[ShotDraft] = []
    patterns: PatternFill | None = None
    for i, (spec, sec) in enumerate(zip(specs, sections)):
        if varieties[i].layouts and patterns is None:
            patterns = PatternFill(project, registry, catalog)  # loads patterns and probes clips once
        drafts += plan_section(i, spec, sec, project, varieties[i], section_rng(project, keys[i], "cuts"), patterns)
    apply_section_patterns(drafts, specs, registry)

    picker = TransitionPicker(project, specs, varieties, keys, registry)
    names = picker.names(drafts)
    shots: list[TimelineShot] = []
    for k, d in enumerate(drafts):
        dur = picker.duration(k, names[k], drafts)
        registry.get("layouts", d.layout)  # fail early on typos
        for e in d.effects:
            registry.get("effects", e.type)  # fail early on typos
        shots.append(TimelineShot(d.start, d.end, d.section, d.layout, [], names[k], dur, d.label, d.spec_index,
                                  list(d.effects), d.pattern))

    follows = cast_slots(project, drafts, shots, sections, registry, footage, varieties, keys, catalog)
    tl = Timeline(duration, sections, shots)
    from ..clipsync import sync_timeline
    sync_timeline(project, tl, catalog=catalog)
    from ..effects import apply_time_effects
    apply_time_effects(project, tl, registry, catalog)  # after sync: a speed ramp sets its own in-point
    resolve_follows(tl, follows)  # last: a slot continuing a ramped one picks up where the ramp ends
    return tl

"""Casting: who plays in each slot. Explicit clips and placeholders from the choreography, then footage
picked by a sequencer for every slot left open, matched to the slot's shape (vertical clips for tall
triptych columns, widescreen clips for wide panels)."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Sequence

from ..choreography import Project, SlotSpec, VarietySettings
from ..footage import FootageCatalog, shape_of_size
from ..plugins import Registry, SourceClip
from ..timeline.colors import shade
from ..timeline.model import Slot, TimelineSection, TimelineShot
from .draft import ShotDraft
from .seeding import section_rng


def source_clips(project: Project, catalog: FootageCatalog) -> list[SourceClip]:
    out = []
    for c in project.clips:
        path = project.resolve(c.path)
        if not catalog.exists(path):
            continue  # animatics run without footage
        info = catalog.facts(path)
        if not info.has_video:
            raise ValueError(f"{c.path} has no video stream")
        end = c.end if c.end is not None else (info.duration or 0.0)
        if info.duration is not None:
            end = min(end, info.duration)
        if end - c.start <= 0:
            raise ValueError(f"Clip {c.path} has no usable footage between {c.start}s and {end}s")
        out.append(SourceClip(path, float(c.start), float(end)))
    return out


def cast_slots(project: Project, drafts: Sequence[ShotDraft], shots: list[TimelineShot],
                sections: list[TimelineSection], registry: Registry, footage: bool,
                varieties: Sequence[VarietySettings], keys: Sequence[str],
                catalog: FootageCatalog) -> list[tuple[int, int, SlotSpec]]:
    """Give every slot either explicit content, sequencer-picked footage, or a placeholder.

    Returns the slots that follow a slot of the previous shot, as (shot index, slot index, spec); they
    are filled in by timeline.follows.resolve_follows once the slots they follow are final.
    """
    clips = source_clips(project, catalog) if footage else []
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
            if spec.clip and path is not None and not catalog.exists(path):
                if footage:
                    raise FileNotFoundError(f"Clip not found: {spec.clip}")
                label, path = spec.label or Path(spec.clip).name, None
            shot.slots.append(Slot(path, spec.start, label, spec.color or shade(color, j), sync=spec.sync is not False,
                                   audio=bool(spec.audio),
                                   volume=spec.volume if spec.volume is not None else 1.0, name=slot_name))
            # Labels are choreography notes; only an explicit color keeps a slot a color field.
            if path is None and not spec.color and clips:
                needs.append((k, j))

    # A slot that later shots continue ("follow") needs a clip that lasts the whole run, not just its shot.
    continued_by: dict[tuple[int, int], tuple[int, int]] = {}
    for k, j, _spec in follows:
        followed = shots[k].slots[j].follows
        assert followed is not None  # only following slots are listed
        continued_by[(k - 1, followed)] = (k, j)

    def hold(k: int, j: int) -> float:
        total, cur = 0.0, (k, j)
        while True:
            sh = shots[cur[0]]
            total += sh.end - sh.start
            if cur not in continued_by:
                return total + sh.transition_duration
            cur = continued_by[cur]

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
            shape = shape_of_size(panels[0].w, panels[0].h) if panels else "horizontal"
            sec = shots[k].section
            groups.setdefault((sec if getattr(sequencer_for(sec), "per_section", False) else -1, shape),
                              []).append((k, j))
        # A repeat of a section (the second A) looks for footage its earlier repeats didn't use, so it feels
        # familiar without being a copy. Only sections planned on their own, and only while enough is left.
        shown: dict[str, set[Path]] = {}
        for (sec, shape), group in groups.items():
            pool = [c for c in clips if catalog.facts(c.path).shape == shape] or clips
            specs = project.sections
            repeat = specs[sections[sec].spec_index].group if 0 <= sec and sections[sec].spec_index < len(specs) else None
            if repeat is not None:
                fresh = [c for c in pool if c.path not in shown.get(repeat, set())]
                if len(fresh) >= min(len(group), len(pool) // 2 + 1):
                    pool = fresh
            sequencer = sequencer_for(sec) if sec >= 0 else fallback
            if sec >= 0:  # planned on its own: edits elsewhere never re-roll this section's footage
                rng = section_rng(project, keys[sec], f"clips:{shape}")
            picked = sequencer.plan(pool, [hold(k, j) for k, j in group], rng)
            if len(picked) != len(group):
                raise RuntimeError(f"Sequencer '{sequencer.name}' returned {len(picked)} shots, "
                                   f"expected {len(group)}")
            for (k, j), pick in zip(group, picked):
                slot = shots[k].slots[j]
                slot.clip, slot.start, slot.label = pick.path, pick.start, pick.path.name
                if repeat is not None:
                    shown.setdefault(repeat, set()).add(pick.path)
    return follows


def clip_shape_of(path: Path, catalog: FootageCatalog) -> str:
    return catalog.facts(path).shape

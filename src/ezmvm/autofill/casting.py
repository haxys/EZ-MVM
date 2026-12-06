"""Casting: who plays in each slot. Explicit clips and placeholders from the choreography, then footage
picked by a sequencer for every slot left open, matched to the slot's shape (vertical clips for tall
triptych columns, widescreen clips for wide panels)."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Sequence

from ..choreography import Project, SlotSpec, VarietySettings
from ..footage import FootageCatalog, fits_panel
from ..plugins import Registry, SourceClip
from ..timeline.colors import shade
from ..timeline.fit import slot_shapes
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
                                       name=slot_name, follow=spec.follow, align=spec.align))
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
                                   volume=spec.volume if spec.volume is not None else 1.0, name=slot_name,
                                   align=spec.align))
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
        # clips fill wide ones. A slot continued into later shots needs a clip that fits every panel it
        # runs through: a vertical clip never goes into a square or wide panel (footage.fits_panel).
        W, H = project.output.width, project.output.height
        shapes_of: dict[str, dict[int, str]] = {}

        def panel_shape(k: int, j: int) -> str:
            layout = shots[k].layout
            if layout not in shapes_of:
                shapes_of[layout] = slot_shapes(registry, layout, W, H)
            return shapes_of[layout].get(j, "horizontal")

        def run_shape(k: int, j: int) -> str:
            shape, cur = panel_shape(k, j), (k, j)
            while cur in continued_by:
                cur = continued_by[cur]
                if not fits_panel(shape, panel_shape(*cur)):
                    shape = panel_shape(*cur)
            return shape

        groups: dict[tuple[int, str], list[tuple[int, int]]] = {}
        for k, j in needs:
            shape = run_shape(k, j)
            sec = shots[k].section
            groups.setdefault((sec if getattr(sequencer_for(sec), "per_section", False) else -1, shape),
                              []).append((k, j))
        # A repeat of a section (the second A) is told which stretches of footage its earlier repeats showed,
        # so it can show other parts (or other clips): familiar, not a copy. Only sequencers that take `shown`.
        shown: dict[str, dict[Path, list[float]]] = {}
        specs = project.sections
        for (sec, shape), group in groups.items():
            pool = ([c for c in clips if catalog.facts(c.path).shape == shape]
                    or [c for c in clips if fits_panel(catalog.facts(c.path).shape, shape)] or clips)
            repeat = specs[sections[sec].spec_index].group if 0 <= sec and sections[sec].spec_index < len(specs) else None
            sequencer = sequencer_for(sec) if sec >= 0 else fallback
            if sec >= 0:  # planned on its own: edits elsewhere never re-roll this section's footage
                rng = section_rng(project, keys[sec], f"clips:{shape}")
            lengths = [hold(k, j) for k, j in group]
            if getattr(sequencer, "takes_shown", False):
                picked = sequencer.plan(pool, lengths, rng, shown=shown.get(repeat or "", {}))  # type: ignore[call-arg]
            else:
                picked = sequencer.plan(pool, lengths, rng)
            if len(picked) != len(group):
                raise RuntimeError(f"Sequencer '{sequencer.name}' returned {len(picked)} shots, "
                                   f"expected {len(group)}")
            for (k, j), pick in zip(group, picked):
                slot = shots[k].slots[j]
                slot.clip, slot.start, slot.label = pick.path, pick.start, pick.path.name
                if repeat is not None:
                    shown.setdefault(repeat, {}).setdefault(pick.path, []).append(pick.start)
        auto = {(k, j) for k, j in needs}
        _no_clip_twice_on_screen(shots, auto, clips, catalog, hold, run_shape)
    return follows


def _no_clip_twice_on_screen(shots: list[TimelineShot], auto: set[tuple[int, int]], clips: list[SourceClip],
                             catalog: FootageCatalog, hold, run_shape) -> None:
    """Never show one clip in two panels at once: a sequencer-picked slot whose clip another panel of the same
    shot already shows (placed there, picked, or carried over from the shot before) gets another clip of the
    same shape, the least-used one that is long enough. Clips you placed are never changed. If every clip is
    already on screen, the repeat stays (there is not enough footage to avoid it)."""
    uses: dict[Path, int] = {}
    starts: dict[Path, list[float]] = {}
    for sh in shots:
        for sl in sh.slots:
            if sl.clip is not None:
                uses[sl.clip] = uses.get(sl.clip, 0) + 1
                starts.setdefault(sl.clip, []).append(sl.start)

    def fresh_start(c: SourceClip, need: float) -> float:
        """The in-point furthest from the stretches of this clip already shown (its start if none were)."""
        used, slack = starts.get(c.path, []), max(0.0, c.length - need)
        if not used or slack <= 0:
            return c.start
        options = [round(c.start + slack * i / 8, 3) for i in range(9)]
        return max(options, key=lambda t: min(abs(t - u) for u in used))

    def showing(k: int, j: int) -> Path | None:
        sl = shots[k].slots[j]
        while sl.follows is not None and k > 0:  # a carried-over clip: whatever the slot it follows shows
            k -= 1
            sl = shots[k].slots[sl.follows]
        return sl.clip

    for k, sh in enumerate(shots):
        on_screen: set[Path] = set()
        order = sorted(range(len(sh.slots)), key=lambda j: (k, j) in auto)  # fixed content claims its clip first
        for j in order:
            path = showing(k, j)
            if path is None:
                continue
            if path in on_screen and (k, j) in auto:
                sl = sh.slots[j]
                shape = catalog.facts(path).shape
                need = hold(k, j)
                spare = [c for c in clips if c.path not in on_screen]
                fits = [c for c in spare if fits_panel(catalog.facts(c.path).shape, run_shape(k, j))]
                spare = [c for c in fits if catalog.facts(c.path).shape == shape] or fits
                spare = [c for c in spare if c.length >= need] or spare
                if spare:
                    pick = min(spare, key=lambda c: (uses.get(c.path, 0), str(c.path)))
                    uses[path] -= 1
                    uses[pick.path] = uses.get(pick.path, 0) + 1
                    sl.clip, sl.start, sl.label = pick.path, fresh_start(pick, need), pick.path.name
                    starts.setdefault(pick.path, []).append(sl.start)
                    path = pick.path
            on_screen.add(path)


def clip_shape_of(path: Path, catalog: FootageCatalog) -> str:
    return catalog.facts(path).shape

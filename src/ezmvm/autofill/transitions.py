"""Transitions between generated shots.

Every cut gets, in order of precedence: the shot's own transition; a layout-aware one where the layout
changes (`transitions.layout_change`, or an automatic pick); else one from the section's pool (or the
project's), chosen by a `PoolChooser`: cycling through it, at random by `transitions.seed`, or at random
per section when Variety "Mix transitions" is on. A new way to choose is a new PoolChooser.
"""

from __future__ import annotations

import random
from typing import Protocol, Sequence

from ..choreography import Project, SectionSpec, VarietySettings
from ..plugins import Registry
from ..plugins.base import visible_columns
from .draft import ShotDraft
from .seeding import section_rng
from .section_patterns import PATTERN_TRANSITIONS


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


class PoolChooser(Protocol):
    def choose(self, pool: Sequence[str], k: int, drafts: Sequence[ShotDraft]) -> str:
        """The transition out of shot k, from `pool`."""


class CycleChooser:
    """Go through the pool in order, counting from each section's first shot, so pinning earlier shots
    doesn't reshuffle later ones."""

    def choose(self, pool: Sequence[str], k: int, drafts: Sequence[ShotDraft]) -> str:
        c = sum(1 for e in drafts[:k] if e.section == drafts[k].section)
        return pool[c % len(pool)]


class RandomChooser:
    """Random picks from one rng for the whole video (`transitions.mode = "random"`)."""

    def __init__(self, seed: int | None) -> None:
        self.rng = random.Random(seed)

    def choose(self, pool: Sequence[str], k: int, drafts: Sequence[ShotDraft]) -> str:
        return self.rng.choice(pool)


class SectionRandomChooser:
    """Variety "Mix transitions": random picks seeded per section, so other sections never re-roll them."""

    def __init__(self, project: Project, keys: Sequence[str]) -> None:
        self.project, self.keys = project, keys
        self.rngs: dict[int, random.Random] = {}

    def choose(self, pool: Sequence[str], k: int, drafts: Sequence[ShotDraft]) -> str:
        sec = drafts[k].section
        if sec not in self.rngs:
            self.rngs[sec] = section_rng(self.project, self.keys[sec], "transitions")
        return self.rngs[sec].choice(pool)


MODES = ("cycle", "random")


class TransitionPicker:
    """Names the transition out of every shot and sizes its duration."""

    def __init__(self, project: Project, specs: Sequence[SectionSpec], varieties: Sequence[VarietySettings],
                 keys: Sequence[str], registry: Registry) -> None:
        self.project, self.specs, self.varieties, self.registry = project, specs, varieties, registry
        self.mixed = SectionRandomChooser(project, keys)
        mode = project.transitions.mode
        self.plain: PoolChooser | None = (CycleChooser() if mode == "cycle" else
                                          RandomChooser(project.transitions.seed) if mode == "random" else None)
        self.layout_change_at: set[int] = set()

    def _chooser(self, section: int) -> PoolChooser:
        if self.varieties[section].transitions:
            return self.mixed
        if self.plain is None:
            raise ValueError("transitions.mode must be 'cycle' or 'random'")
        return self.plain

    def names(self, drafts: Sequence[ShotDraft]) -> list[str | None]:
        """One name per shot: the transition into the next shot (None after the last)."""
        t = self.project.transitions
        names: list[str | None] = []
        lc_count = 0
        self.layout_change_at = set()
        for k, d in enumerate(drafts[:-1]):
            if d.transition:
                names.append(d.transition)
                continue
            nxt = drafts[k + 1]
            if nxt.layout != d.layout and t.layout_change != []:
                self.layout_change_at.add(k)
                if t.layout_change:
                    names.append(t.layout_change[lc_count % len(t.layout_change)])
                    lc_count += 1
                else:
                    follows = any(sp.follow for sp in nxt.spec_slots)
                    names.append(auto_layout_transition(d.layout, nxt.layout, self.registry, follows))
                continue
            spec = self.specs[d.section]
            swap = spec.pattern and nxt.section == d.section and nxt.spec_index is None
            pool = spec.transitions or (PATTERN_TRANSITIONS if swap else None) or t.pool or ["cut"]
            names.append(self._chooser(d.section).choose(pool, k, drafts))
        names.append(None)
        return names

    def duration(self, k: int, name: str | None, drafts: Sequence[ShotDraft]) -> float:
        """Seconds the transition out of shot k overlaps the next shot: the shot's own, or the default for
        its kind, never more than half of either shot. Cuts (and transitions without a duration) take 0."""
        if not name or not self.registry.get("transitions", name).uses_duration:
            return 0.0
        t = self.project.transitions
        d, nxt = drafts[k], drafts[k + 1]
        default = t.layout_change_duration if k in self.layout_change_at else t.duration
        want = d.transition_duration if d.transition_duration is not None else default
        limit = 0.5 * min(d.end - d.start, nxt.end - nxt.start)
        return round(min(want, limit), 3)

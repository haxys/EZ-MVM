"""Auto-fill's "Varied layouts": fill a gap with patterns, little multi-shot edits that change layout and
carry clips from shot to shot. A pattern is only used where it fits the time left and the footage can play
it (enough clips of the right shape, each long enough for its whole run on screen)."""

from __future__ import annotations

import random

from ..choreography import Pattern, Project, SectionSpec, SlotSpec, VarietySettings
from ..footage import FootageCatalog, fits_panel, shape_of_size
from ..plugins import Registry
from ..timeline.model import TimelineSection
from .casting import source_clips
from .cuts import beats_after, choose_cuts
from .draft import ShotDraft
from .planning import Gap


class PatternFill:
    """Fills a gap with patterns (Variety "Varied layouts"): picks ones that fit the time left and that the
    footage can actually play (enough clips of the right shape, long enough for every carried-over role)."""

    AVOID_REPEAT = True

    def __init__(self, project: Project, registry: Registry, catalog: FootageCatalog):
        from .. import patterns as pt
        self.registry = registry
        self.project = project
        self.all = pt.available(project)
        W, H = project.output.width, project.output.height
        self.W, self.H = W, H
        clips = source_clips(project, catalog)
        self.clips = [(c.length, catalog.facts(c.path).shape) for c in clips]
        self._problems = {name: pt.check(a.pattern, registry) for name, a in self.all.items()}

    def candidates(self, var: VarietySettings) -> list[Pattern]:
        names = var.patterns if var.patterns else list(self.all)
        missing = [n for n in names if n not in self.all]
        if missing:
            raise ValueError(f"Unknown pattern(s): {', '.join(missing)} (run `ezmvm patterns` to list them)")
        return [self.all[n].pattern for n in names if not self._problems[n]]

    def _shape(self, layout: str, j: int) -> str:
        panels = [pn for pn in self.registry.create("layouts", layout).panels(self.W, self.H) if pn.slot == j]
        return shape_of_size(panels[0].w, panels[0].h) if panels else "horizontal"

    def _roles(self, pattern: Pattern) -> list[list[str]]:
        """Each step's role per slot, with blanks made into fresh unique roles."""
        out, fresh = [], 0
        for st in pattern.steps:
            slots = self.registry.get("layouts", st.layout).slots
            row = []
            for j in range(len(slots)):
                r = st.roles[j] if j < len(st.roles) and st.roles[j] else ""
                if not r:
                    fresh += 1
                    r = f"_{fresh}"
                row.append(r)
            out.append(row)
        return out

    def _mix(self, pattern: Pattern) -> float:
        """How well a pattern suits the footage: the average share of clips with each of its slots' shapes
        (plus a floor), so a pile of vertical clips makes triptychs common and a few of them still show up."""
        if not self.clips:
            return 1.0
        shapes = [self._shape(st.layout, j) for st in pattern.steps
                  for j in range(len(self.registry.get("layouts", st.layout).slots))]
        share = lambda sh: sum(1 for _, s in self.clips if s == sh) / len(self.clips)
        return sum(0.15 + share(sh) for sh in shapes) / len(shapes)

    def _footage_ok(self, pattern: Pattern, durations: list[float]) -> bool:
        """Can the clips play this pattern? Every role needs its own clip of the right shape that lasts its
        whole time on screen; roles never on screen together may share one (the sequencer spreads them).
        A vertical clip can't play a role that is ever in a square or wide panel."""
        if not self.clips:
            return True  # nothing to check against (no footage yet): plan the edit anyway
        rows = self._roles(pattern)
        need: dict[str, list] = {}  # role -> [seconds, shape, first step, last step]
        for k, (st, row) in enumerate(zip(pattern.steps, rows)):
            for j, r in enumerate(row):
                if r in need:
                    need[r][0] += durations[k]
                    need[r][3] = k
                    if not fits_panel(need[r][1], self._shape(st.layout, j)):  # carried into a wider panel
                        need[r][1] = self._shape(st.layout, j)
                else:
                    need[r] = [durations[k], self._shape(st.layout, j), k, k]
        busy: dict[int, list[tuple[int, int]]] = {}
        for secs, shape, a, b in sorted(need.values(), key=lambda x: -x[0]):
            same = ([n for n, (ln, sh) in enumerate(self.clips) if sh == shape]
                    or [n for n, (ln, sh) in enumerate(self.clips) if fits_panel(sh, shape)])
            free = [n for n in same if self.clips[n][0] >= secs - 0.05
                    and all(b < c or a > d for c, d in busy.get(n, []))]
            if not free:
                return False
            n = min(free, key=lambda n: (len(busy.get(n, [])), self.clips[n][0]))  # keep long clips for holds
            busy.setdefault(n, []).append((a, b))
        return True

    def fill(self, gap: Gap, variety: VarietySettings, rng: random.Random) -> list[ShotDraft]:
        return self.plan(gap.index, gap.spec, gap.section, gap.start, gap.first - 1 + gap.offset, gap.min_shot,
                         variety, rng, gap.shots_before)

    def plan(self, i: int, spec: SectionSpec, sec: TimelineSection, pos: float, origin: float, min_shot: float,
             var: VarietySettings, rng: random.Random, n0: int) -> list[ShotDraft]:
        grid = sec.grid
        bpb = sec.meter.beats_per_bar if sec.meter else 4
        cands = self.candidates(var)
        drafts: list[ShotDraft] = []
        a = float(origin)  # beat position where the next pattern's bars start
        start_t = pos
        end_pos = grid.position(sec.end)
        prev_name = None
        while start_t < sec.end - 1e-6:
            fitting = []
            for p in cands:
                marks, t = [], a
                for st in p.steps:
                    t += st.bars * bpb
                    marks.append(t)
                if marks[-1] > end_pos + 0.05:
                    continue
                times = [start_t] + [grid.time_at(x) for x in marks]
                if sec.end - times[-1] < min_shot - 0.03:  # don't leave a sliver: last step runs to the end
                    times[-1] = sec.end
                durs = [b - c for c, b in zip(times, times[1:])]
                if min(durs) < min_shot - 0.03 or not self._footage_ok(p, durs):
                    continue
                fitting.append((p, times, marks[-1]))
            if self.AVOID_REPEAT and len(fitting) > 1:
                fitting = [f for f in fitting if f[0].name != prev_name] or fitting
            if not fitting:
                break
            weights = [(max(f[0].weight, 0.0) or 1e-6) * self._mix(f[0]) for f in fitting]
            p, times, a = rng.choices(fitting, weights=weights)[0]
            rows = self._roles(p)
            prev_slots: dict[str, str] = {}
            for k, st in enumerate(p.steps):
                names = self.registry.get("layouts", st.layout).slots
                slots = [SlotSpec(follow=prev_slots[r]) if r in prev_slots else SlotSpec() for r in rows[k]]
                prev_slots = {r: names[j] for j, r in enumerate(rows[k])}
                last = k == len(p.steps) - 1
                drafts.append(ShotDraft(times[k], times[k + 1], i, st.layout, slots, None if last else st.transition,
                                     None, f"{spec.name} {n0 + len(drafts) + 1}", None, list(spec.effects or []),
                                     p.name))
            prev_name = p.name
            start_t = times[-1]
        if start_t < sec.end - 1e-6:  # no pattern fits what's left: plain shots in the section's layout
            ahead = beats_after(sec.beats, start_t)
            every = spec.every or self.project.beats.every
            cuts = choose_cuts(ahead[every - 1:], start_t, sec.end, every, 0, min_shot)
            if drafts and cuts[-1] - cuts[0] < min_shot:
                drafts[-1].end = sec.end
            else:
                for c, b in zip(cuts, cuts[1:]):
                    drafts.append(ShotDraft(c, b, i, spec.layout, [], None, None, f"{spec.name} {n0 + len(drafts) + 1}",
                                         None, list(spec.effects or [])))
        return drafts

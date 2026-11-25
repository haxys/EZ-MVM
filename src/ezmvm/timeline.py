"""Turns a project plus detected beats into a concrete edit: cut points, shots and transitions."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np

from .config import Project
from .media import probe
from .plugins import Registry, Shot, SourceClip


@dataclass
class Segment:
    """One shot on the output timeline, and how it hands over to the next one."""

    shot: Shot
    start: float               # output time at which this shot first appears
    end: float                 # output time of the next cut (the beat)
    transition: str | None     # transition into the NEXT segment (None for the last one)
    transition_duration: float = 0.0


@dataclass
class EditPlan:
    duration: float
    beats: np.ndarray
    cuts: list[float]
    segments: list[Segment] = field(default_factory=list)

    @property
    def bpm(self) -> float | None:
        if len(self.beats) < 2:
            return None
        return float(60.0 / np.median(np.diff(self.beats)))


def choose_cuts(beats: np.ndarray, duration: float, every: int, offset: int, min_shot: float) -> list[float]:
    """Cut on every Nth beat, never closer than `min_shot` seconds. Returns boundaries incl. 0 and end."""
    picked = [float(b) for b in beats[offset::every] if min_shot <= b <= duration - min_shot]
    cuts = [0.0]
    for b in picked:
        if b - cuts[-1] >= min_shot:
            cuts.append(b)
    cuts.append(duration)
    return cuts


def pick_transitions(names: Sequence[str], count: int, mode: str, rng: random.Random) -> list[str]:
    if not names:
        names = ["cut"]
    if mode == "random":
        return [rng.choice(list(names)) for _ in range(count)]
    if mode != "cycle":
        raise ValueError("transitions.mode must be 'cycle' or 'random'")
    return [names[i % len(names)] for i in range(count)]


def source_clips(project: Project) -> list[SourceClip]:
    out = []
    for c in project.clips:
        path = project.resolve(c.path)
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


def build_plan(project: Project, beats: np.ndarray, duration: float, registry: Registry) -> EditPlan:
    b, t = project.beats, project.transitions
    rng = random.Random(t.seed)
    cuts = choose_cuts(beats, duration, b.every, b.offset, b.min_shot)
    n = len(cuts) - 1
    names = pick_transitions(t.pool, n - 1, t.mode, rng)
    for name in set(names):
        registry.get("transitions", name)  # fail early on typos

    # Transition k (between shot k and k+1) starts on the cut and runs into shot k+1, so it
    # can't be longer than half of either neighbouring shot.
    trans_durs = []
    for k, name in enumerate(names):
        cls = registry.get("transitions", name)
        if not cls.uses_duration:
            trans_durs.append(0.0)
            continue
        limit = 0.5 * min(cuts[k + 1] - cuts[k], cuts[k + 2] - cuts[k + 1])
        trans_durs.append(round(min(t.duration, limit), 3))

    # Each shot covers its slot plus the overlap consumed by its outgoing transition.
    lengths = [(cuts[k + 1] - cuts[k]) + (trans_durs[k] if k < n - 1 else 0.0) for k in range(n)]
    sequencer = registry.create("sequencers", project.sequencer.name, **project.sequencer.options)
    shots = sequencer.plan(source_clips(project), lengths, random.Random(project.sequencer.seed))
    if len(shots) != n:
        raise RuntimeError(f"Sequencer '{project.sequencer.name}' returned {len(shots)} shots, expected {n}")

    plan = EditPlan(duration=duration, beats=beats, cuts=cuts)
    for k, shot in enumerate(shots):
        last = k == n - 1
        plan.segments.append(Segment(
            shot=shot, start=cuts[k], end=cuts[k + 1],
            transition=None if last else names[k],
            transition_duration=0.0 if last else trans_durs[k],
        ))
    return plan

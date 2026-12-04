"""Where generated shots cut: every N beats on the plain grid, or varied lengths, syncopation and swing."""

from __future__ import annotations

import math
import random

import numpy as np

from ..choreography import VarietySettings
from ..timeline.model import TimelineSection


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



def beats_after(beats: np.ndarray, t: float) -> np.ndarray:
    """Beats strictly after t (a beat landing right on t counts as 'now', not 'next')."""
    return beats[beats > t + 0.05]



SPLIT_CHANCE = (0.5, 0.3)  # chance a stretch of beats is split, by depth: longer shots stay more common


def split_lengths(n: int, rng: random.Random, depth: int = 0) -> list[int]:
    """Break n beats into shot lengths that add up to n, e.g. 4 -> [4], [2, 2], [2, 1, 1], [1, 1, 2]."""
    if n < 2 or depth >= len(SPLIT_CHANCE) or rng.random() >= SPLIT_CHANCE[depth]:
        return [n]
    a = n // 2 if n % 2 == 0 else rng.choice((n // 2, n - n // 2))  # 5 -> 2+3 or 3+2
    return split_lengths(a, rng, depth + 1) + split_lengths(n - a, rng, depth + 1)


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
            parts = list(split_lengths(whole, rng))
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


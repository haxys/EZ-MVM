"""Seeded randomness for auto-fill: every pick is made per section and per purpose, so the same seed always
gives the same video, and editing one section never re-rolls another."""

from __future__ import annotations

import random
from typing import Sequence

from ..choreography import Project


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

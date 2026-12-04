"""A planned shot before transitions and footage are chosen."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..choreography import EffectSpec, SlotSpec


@dataclass
class ShotDraft:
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
    pattern: str | None = None

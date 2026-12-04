"""Continued clips: a slot that follows a slot of the previous shot plays on from where that one stopped."""

from __future__ import annotations

from ..choreography import SlotSpec
from ..plugins import Segment, TimeMap
from .model import Timeline


def resolve_follows(tl: Timeline, follows: list[tuple[int, int, SlotSpec]]) -> None:
    """Continue followed slots, in shot order so chains of follows work, after beat sync has run."""
    for k, j, spec in follows:
        prev_shot, slot = tl.shots[k - 1], tl.shots[k].slots[j]
        assert slot.follows is not None  # casting lists only slots that follow one
        prev = prev_shot.slots[slot.follows]
        slot.clip, slot.rate, slot.color = prev.clip, prev.rate, spec.color or prev.color
        slot.label = spec.label or prev.label
        # The new shot starts at the old shot's cut; the old footage under the transition overlaps it.
        if prev.time_map is not None and prev.clip:
            # After a speed ramp, keep going at the ramp's final speed (usually still slow motion).
            last = prev.time_map.segments[-1]
            slot.start = prev.time_map.source_at(prev_shot.end - prev_shot.start)
            slot.time_map = TimeMap((Segment(0.0, round(slot.start, 4), last.speed),), smooth=prev.time_map.smooth)
        else:
            slot.time_map = None
            slot.start = prev.start + prev.rate * (prev_shot.end - prev_shot.start) if prev.clip else 0.0
        slot.audio = prev.audio if spec.audio is None else bool(spec.audio)
        slot.volume = spec.volume if spec.volume is not None else prev.volume


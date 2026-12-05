"""Section patterns (`pattern = "alternate"` on a section): rules that fill the slots of its generated shots."""

from __future__ import annotations

from typing import Sequence

from ..choreography import SectionSpec, SlotSpec
from ..plugins import Registry
from .draft import ShotDraft


PATTERNS = ("alternate", "alternate_reverse")
PATTERN_TRANSITIONS = ["panel_drop"]  # default for a pattern section that sets no transitions


def apply_section_patterns(drafts: list[ShotDraft], specs: Sequence[SectionSpec], registry: Registry) -> None:
    """Fill the slots of generated shots in sections with a `pattern`.

    "alternate": each generated shot keeps the previous shot's middle slots playing (they follow) and
    swaps one outer slot for new footage, alternating first slot, last slot, first slot... A shot that
    starts the section, or follows a different layout, starts fresh. "alternate_reverse" is its mirror:
    last slot, first slot, last slot...
    """
    swaps: dict[int, int] = {}
    for k, d in enumerate(drafts):
        spec = specs[d.section]
        if not spec.pattern:
            continue
        if spec.pattern not in PATTERNS:
            raise ValueError(f"Section '{spec.name}': unknown pattern '{spec.pattern}' (try: {', '.join(PATTERNS)})")
        if d.spec_index is not None or k == 0 or d.pattern:
            continue
        prev = drafts[k - 1]
        names = registry.get("layouts", d.layout).slots
        if prev.section != d.section or prev.layout != d.layout or len(names) < 2:
            continue
        n = swaps.get(d.section, 0)
        swaps[d.section] = n + 1
        first = len(names) - 1 if spec.pattern == "alternate_reverse" else 0
        side = first if n % 2 == 0 else len(names) - 1 - first
        d.spec_slots = [SlotSpec() if j == side else SlotSpec(follow=name) for j, name in enumerate(names)]

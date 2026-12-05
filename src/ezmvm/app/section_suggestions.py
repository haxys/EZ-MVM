"""Auto sections, as the front ends show them: one row of text per suggested section."""

from __future__ import annotations

from collections.abc import Sequence

from ..song import SuggestedSection
from .shot_notes import clock

SUGGESTION_COLUMNS = ("Start", "Length", "Section", "Repeat", "Energy")


def suggestion_rows(suggestions: Sequence[SuggestedSection]) -> list[tuple[str, str, str, str, str]]:
    """(start, length, name, repeat group, energy) for each suggestion, e.g. ('0:16', '8 bars', 'B1 · high',
    'B (1 of 3)', 'high ▮▮▮')."""
    totals: dict[str, int] = {}
    for s in suggestions:
        if s.group is not None:
            totals[s.group] = totals.get(s.group, 0) + 1
    rows = []
    for s in suggestions:
        if s.group is None:
            rows.append((clock(round(s.start, 1)), f"{s.end - s.start:.1f} s", s.name, "—", "—"))
            continue
        length = f"{s.bars} bar{'s' if s.bars != 1 else ''}"
        repeat = f"{s.group} ({s.repeat} of {totals[s.group]})" if totals[s.group] > 1 else f"{s.group} (once)"
        meter = "▮" * (1 + ("low", "mid", "high").index(s.energy))
        rows.append((clock(round(s.start, 1)), length, s.name, repeat, f"{s.energy} {meter}"))
    return rows

"""Where each clip sits on screen, so a clip that continues across a cut keeps its framing.

A fresh clip is scaled to cover its panel and centred in it, or lined up with the panel's left or right edge
if its slot sets `align` (the overflow on the other side is cut off). A slot that `follow`s a slot of the previous
shot keeps that clip's on-screen placement (same size, same position): the new panel just shows a different
window of it. Going from full frame to the wide 2/3 of `wide_left` therefore keeps the clip's left edge on
the frame's left edge, and a triptych column that continues it shows exactly the pixels that were there.

A continued slot that sets `align` is re-framed at the cut as if fresh (a visible jump, so it transitions).

When the old placement doesn't cover the new panel, the clip moves as little as it can: it slides until it
covers the panel (so it lines up with the panel's edge), or, if it is too small, it is scaled up around its
centre. Both are visible jumps; they only happen when a continued clip needs more picture than it had.

Placements apply to `fit = "crop"`, to clips whose size is known, and to slots shown in exactly one
unmirrored panel. Anything else is fitted per panel as before (placement None).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .plugins import Panel, Registry


@dataclass(frozen=True)
class Placement:
    """The scaled clip's rectangle in frame coordinates (it usually extends past its panel)."""

    x: int
    y: int
    w: int
    h: int

    def covers(self, pn: Panel) -> bool:
        return (self.x <= pn.x and self.y <= pn.y and self.x + self.w >= pn.x + pn.w
                and self.y + self.h >= pn.y + pn.h)

    def crop(self, pn: Panel) -> tuple[int, int]:
        """Top-left of the panel's window into the scaled clip."""
        return pn.x - self.x, pn.y - self.y


def _even_up(v: float) -> int:
    n = math.ceil(v - 1e-6)
    return n + n % 2


def _scaled(cw: int, ch: int, w: int, h: int) -> tuple[int, int]:
    """Smallest even size with the clip's aspect ratio that covers w x h."""
    s = max(w / cw, h / ch)
    return max(w, _even_up(cw * s)), max(h, _even_up(ch * s))


ALIGN_FRACTION = {"left": 0.0, "center": 0.5, "right": 1.0}


def align_fraction(align: str | None) -> float:
    """Where a clip wider than its panel sits: 0 = left edges meet, 0.5 = centred, 1 = right edges meet."""
    return ALIGN_FRACTION.get(align or "center", 0.5)


def cover(pn: Panel, cw: int, ch: int, align: float = 0.5) -> Placement:
    """The clip scaled to cover the panel, centred in it (or lined up with its left/right edge, see align_fraction)."""
    sw, sh = _scaled(cw, ch, pn.w, pn.h)
    return Placement(pn.x + math.floor((pn.w - sw) * align), pn.y + (pn.h - sh) // 2, sw, sh)


def carry(prev: Placement, pn: Panel, cw: int, ch: int) -> Placement:
    """The placement of a continued clip in panel `pn`: `prev` itself if it covers the panel, else the
    smallest move that does (slide; scale up around its centre if it is too small)."""
    if prev.w < pn.w or prev.h < pn.h:
        sw, sh = _scaled(cw, ch, max(pn.w, prev.w), max(pn.h, prev.h))
        cx, cy = prev.x + prev.w / 2, prev.y + prev.h / 2
        prev = Placement(round(cx - sw / 2), round(cy - sh / 2), sw, sh)
    x = min(max(prev.x, pn.x + pn.w - prev.w), pn.x)
    y = min(max(prev.y, pn.y + pn.h - prev.h), pn.y)
    return Placement(x, y, prev.w, prev.h)


def _own_panel(panels: Sequence[Panel], j: int) -> Panel | None:
    mine = [pn for pn in panels if pn.slot == j]
    return mine[0] if len(mine) == 1 and not mine[0].hflip else None


def plan_placements(shots: Sequence, panels_of: Callable[[str], Sequence[Panel]],
                    size_of: Callable[[Path], tuple[int, int] | None]) -> list[list[Placement | None]]:
    """Placement of every slot of every shot (None: fit each panel the usual way)."""
    out: list[list[Placement | None]] = []
    for k, shot in enumerate(shots):
        panels = panels_of(shot.layout)
        row: list[Placement | None] = []
        for j, slot in enumerate(shot.slots):
            pn = _own_panel(panels, j)
            size = size_of(slot.clip) if slot.clip is not None and pn is not None else None
            if size is None or pn is None:
                row.append(None)
                continue
            prev = out[k - 1][slot.follows] if k and slot.follows is not None and slot.follows < len(out[k - 1]) \
                else None
            align = getattr(slot, "align", None)
            row.append(carry(prev, pn, *size) if prev is not None and align is None
                       else cover(pn, *size, align_fraction(align)))
        out.append(row)
    return out


def changed_regions(width: int, height: int, old_panels: Sequence[Panel], new_panels: Sequence[Panel],
                    old_place: Sequence[Placement | None], new_place: Sequence[Placement | None],
                    follows: Sequence[int | None], same_layout: bool) -> tuple[Panel, ...] | None:
    """Parts of the new frame whose picture changes at the cut; the rest shows the same clip, same pixels.

    Returns pieces of the new layout's panels (a panel that only partly keeps its picture is cut down to
    the part that changes), or None if nothing carries on.
    """
    return continuity(width, height, old_panels, new_panels, old_place, new_place, follows, same_layout)[0]


def continuity(width: int, height: int, old_panels: Sequence[Panel], new_panels: Sequence[Panel],
               old_place: Sequence[Placement | None], new_place: Sequence[Placement | None],
               follows: Sequence[int | None], same_layout: bool
               ) -> tuple[tuple[Panel, ...] | None, tuple[Panel, ...]]:
    """(changed, kept): the parts of the new layout's panels whose picture changes at the cut (None if
    everything changes), and the parts that carry on pixel for pixel (a continued clip, same place on screen).

    A transition must leave the kept parts alone, or it breaks the continuity of the clip playing there.
    """
    def keeps(pn: Panel) -> int | None:
        """The old slot this new panel continues pixel-for-pixel, if any."""
        src = follows[pn.slot] if pn.slot < len(follows) else None
        if src is None:
            return None
        new = new_place[pn.slot] if pn.slot < len(new_place) else None
        old = old_place[src] if src < len(old_place) else None
        if new is not None and new == old:
            return src
        if new is None and old is None and same_layout and src == pn.slot:
            return src  # fitted per panel, same panels: the picture is the same
        return None

    full_height = all(p.y == 0 and p.h == height for p in (*old_panels, *new_panels))
    out: list[Panel] = []
    keep: list[Panel] = []
    if full_height and old_panels and new_panels:
        old_owner = _owners(old_panels, width)
        new_owner = _owners(new_panels, width)
        for pn_i, pn in enumerate(new_panels):
            src = keeps(pn)
            start = None
            kstart = None
            for x in range(width + 1):
                mine = x < width and new_owner[x] == pn_i
                change = mine and not (src is not None and old_owner[x] >= 0
                                       and old_panels[old_owner[x]].slot == src
                                       and old_panels[old_owner[x]].hflip == pn.hflip)
                same = mine and not change
                if change and start is None:
                    start = x
                elif not change and start is not None:
                    out.append(Panel(start, 0, x - start, height, pn.slot, pn.hflip))
                    start = None
                if same and kstart is None:
                    kstart = x
                elif not same and kstart is not None:
                    keep.append(Panel(kstart, 0, x - kstart, height, pn.slot, pn.hflip))
                    kstart = None
    else:
        for pn in new_panels:
            src = keeps(pn)
            if src is None or not any(o.slot == src and (o.x, o.y, o.w, o.h, o.hflip) ==
                                      (pn.x, pn.y, pn.w, pn.h, pn.hflip) for o in old_panels):
                out.append(pn)
            else:
                keep.append(pn)
    if not keep and not same_layout:
        return None, ()  # everything changes
    return tuple(out), tuple(keep)


def _owners(panels: Sequence[Panel], width: int) -> list[int]:
    """Index of the topmost panel at each x (later panels are on top), -1 where there is none."""
    owner = [-1] * width
    for i, p in enumerate(panels):
        for x in range(max(0, p.x), min(width, p.x + p.w)):
            owner[x] = i
    return owner


def timeline_placements(tl, registry: Registry, width: int, height: int, fit: str,
                        size_of: Callable[[Path], tuple[int, int] | None]) -> list[list[Placement | None]]:
    if fit != "crop":
        return [[None] * len(s.slots) for s in tl.shots]
    cache: dict[str, list[Panel]] = {}

    def panels_of(name: str) -> list[Panel]:
        if name not in cache:
            cache[name] = registry.create("layouts", name).panels(width, height)
        return cache[name]

    return plan_placements(tl.shots, panels_of, size_of)


__all__ = ["Placement", "align_fraction", "cover", "carry", "plan_placements", "changed_regions", "continuity", "timeline_placements"]

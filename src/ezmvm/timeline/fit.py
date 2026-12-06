"""Clip shape against panel shape: a vertical clip may only fill a vertical panel (see footage.fits_panel).

The resolver doesn't refuse such a placement: it marks the slot (`Slot.misfit`) so the timeline editor can
show it as invalid, and the final render refuses to start until it is fixed.
"""

from __future__ import annotations

from ..footage import FootageCatalog, misfit_note, shape_of_size
from ..plugins import Registry
from .model import Timeline


def slot_shapes(registry: Registry, layout: str, width: int, height: int) -> dict[int, str]:
    """The shape of each slot's panel(s) in a layout at the output size. A slot shown in several panels
    gets the least vertical shape among them (all built-in layouts give a slot's panels the same size)."""
    rank = {"vertical": 0, "square": 1, "horizontal": 2}
    out: dict[int, str] = {}
    for pn in registry.create("layouts", layout).panels(width, height):
        shape = shape_of_size(pn.w, pn.h)
        if rank[shape] >= rank[out.get(pn.slot, "vertical")]:
            out[pn.slot] = shape
    return out


def mark_misfits(tl: Timeline, registry: Registry, catalog: FootageCatalog, width: int, height: int) -> None:
    """Set `misfit` on every slot whose clip can't fill its panel (continued clips included)."""
    shapes: dict[str, dict[int, str]] = {}
    for shot in tl.shots:
        if shot.layout not in shapes:
            shapes[shot.layout] = slot_shapes(registry, shot.layout, width, height)
        for j, slot in enumerate(shot.slots):
            slot.misfit = None
            if slot.clip is None or j not in shapes[shot.layout]:
                continue
            try:
                facts = catalog.facts(slot.clip)
            except Exception:
                continue  # unreadable clip: reported elsewhere
            slot.misfit = misfit_note(facts.shape if facts.has_video else None, shapes[shot.layout][j])


def misfits(tl: Timeline) -> list[str]:
    """One plain-language problem per slot marked invalid, for the CLI and the render check."""
    out = []
    for k, shot in enumerate(tl.shots):
        sec = tl.sections[shot.section].name
        for slot in shot.slots:
            if slot.misfit and slot.clip is not None:
                where = f" '{slot.name}'" if len(shot.slots) > 1 and slot.name else ""
                out.append(f"{slot.misfit}: {slot.clip.name} in shot {k + 1}{where} at {shot.start:.2f}s "
                           f"(section '{sec}', {shot.layout}). Use a vertical panel or another clip.")
    return out

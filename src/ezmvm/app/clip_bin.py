"""The Timeline tab's clip bin, without widgets: what each clip shows and the order the clips are listed in."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..choreography import Project
from ..footage import FootageCatalog, fits_panel
from ..plugins import Registry
from ..timeline import Timeline
from ..timeline.fit import slot_shapes

SHAPE_FILTERS = [("All clips", "all"), ("Vertical", "vertical"), ("Square", "square"), ("Horizontal", "horizontal")]


@dataclass(frozen=True)
class BinEntry:
    path: str            # absolute
    info: str            # second line of the label
    used: int = 0        # times used on the timeline (including slots the sequencer filled)
    usable: float | None = None  # seconds between the clip's trim points (None: unknown)
    shape: str | None = None     # "vertical" / "square" / "horizontal" as displayed (None: unreadable)
    placed: int = 0      # slots of the project's own shots that name this clip (the user put it there)
    readable: bool = True        # the file could be read (so it can have a thumbnail)

    @property
    def label(self) -> str:
        return f"{Path(self.path).name}\n{self.info}" + (f" · used {self.used}×" if self.used else "")

    @property
    def placed_note(self) -> str:
        return f"\nPlaced in {self.placed} slot{'s' if self.placed != 1 else ''}" if self.placed else ""


@dataclass(frozen=True)
class BinRow:
    entry: BinEntry
    too_short: bool      # shorter than the footage the selected shot (or slot) needs
    in_selection: bool = False  # used by the selected shot or section
    wrong_shape: str | None = None  # the selected panel's shape, when this clip can't fill it (vertical clip)

    @property
    def dimmed(self) -> bool:
        return self.too_short or self.wrong_shape is not None

    def tooltip(self, need: float | None) -> str:
        e = self.entry
        text = e.path + e.placed_note + ("\nUsed in the selection" if self.in_selection else "")
        if self.too_short and need is not None and e.usable is not None:
            text += f"\nToo short: {e.usable:.1f}s usable, this needs {need:.1f}s"
        if self.wrong_shape:
            text += f"\nVertical: can't fill a {self.wrong_shape} panel (it would be zoomed in and grainy)"
        return text


def _count(keys) -> dict[str, int]:
    out: dict[str, int] = {}
    for k in keys:
        out[k] = out.get(k, 0) + 1
    return out


def bin_entries(project: Project, tl: Timeline, catalog: FootageCatalog) -> list[BinEntry]:
    """One entry per project clip, in project order."""
    used = _count(str(sl.clip) for shot in tl.shots for sl in shot.slots if sl.clip is not None)
    placed = _count(str(project.resolve(spec.clip)) for section in project.sections for shot in section.shots
                    for spec in shot.slots if spec.clip and not spec.follow)
    entries = []
    for c in project.clips:
        path = str(project.resolve(c.path))
        try:
            facts = catalog.facts(Path(path))
        except Exception:
            entries.append(BinEntry(path, "missing", used.get(path, 0), placed=placed.get(path, 0), readable=False))
            continue
        shape = facts.shape if facts.has_video else None
        text = f"{facts.duration or 0:.1f}s · {shape or '?'}"
        if c.beats:
            text += f" · ♪{len(c.beats)}"
        usable = None
        if facts.duration is not None:
            end = min(c.end, facts.duration) if c.end is not None else facts.duration
            usable = max(0.0, end - c.start)
        entries.append(BinEntry(path, text, used.get(path, 0), usable, shape, placed.get(path, 0)))
    return entries


def selection_clips(tl: Timeline | None, shot: int | None = None, section: int | None = None) -> set[str]:
    """The clips (absolute paths) on screen in the selected shot, or in any shot of the selected section,
    including the ones the sequencer filled in."""
    if tl is None:
        return set()
    if shot is not None:
        shots = tl.shots[shot:shot + 1]
    elif section is not None:
        shots = [s for s in tl.shots if s.section == section]
    else:
        return set()
    return {str(sl.clip) for s in shots for sl in s.slots if sl.clip is not None}


def selection_panel_shape(registry: Registry, tl: Timeline | None, shot: int | None, slot: int | None,
                          width: int, height: int) -> str | None:
    """The shape of the selected panel when a vertical clip can't fill it ("square" or "horizontal"), else None.

    With a slot selected, that slot's panel; with only a shot selected, the shot when none of its panels is
    vertical (a triptych column or a narrow side still takes a vertical clip, so nothing is ruled out)."""
    if tl is None or shot is None or shot >= len(tl.shots):
        return None
    shapes = slot_shapes(registry, tl.shots[shot].layout, width, height)
    picked = [shapes[slot]] if slot is not None and slot in shapes else list(shapes.values())
    wide = [sh for sh in picked if not fits_panel("vertical", sh)]
    return wide[0] if wide and len(wide) == len(picked) else None


def drop_misfits(registry: Registry, layout: str, slot: int, paths: list[str], width: int, height: int,
                 catalog: FootageCatalog) -> list[str]:
    """The dropped clips that would land in a panel they can't fill (vertical clips in square or wide panels).
    Several clips fill the slots from `slot` on, as edit.assign_clips does."""
    shapes = slot_shapes(registry, layout, width, height)
    out = []
    for offset, path in enumerate(paths):
        j = slot + offset
        if j not in shapes:
            break
        try:
            facts = catalog.facts(Path(path))
        except Exception:
            continue
        if not fits_panel(facts.shape if facts.has_video else None, shapes[j]):
            out.append(path)
    return out


def _natural(path: str) -> list:
    """Sort key for a file name, ignoring case and reading runs of digits as numbers (clip2 before clip10)."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", Path(path).name.casefold())]


def bin_rows(entries: list[BinEntry], need: float | None = None, shape: str = "all",
             selection: set[str] | frozenset[str] = frozenset(), panel: str | None = None) -> list[BinRow]:
    """The clips of one shape ("all" or one of footage.SHAPES), in the order the bin lists them.

    Clips used by the selected shot or section (`selection`) come first, then clips placed in the
    project's shots, then the rest. With `need` (seconds of footage the selected shot or slot needs),
    clips too short for it are listed after the ones that fit, except the selection's own. With `panel`
    (the selected panel's shape, from selection_panel_shape), clips that can't fill it (vertical ones) are
    grayed out and listed with the too-short ones. Within each group the clips are in alphabetical order
    by file name.
    """
    shown = [e for e in entries if shape == "all" or e.shape == shape]
    rows = [BinRow(e, need is not None and e.usable is not None and e.usable < need - 0.01, e.path in selection,
                   panel if panel is not None and not fits_panel(e.shape, panel) else None)
            for e in shown]
    return sorted(rows, key=lambda r: (not r.in_selection, r.dimmed, not r.entry.placed,
                                       _natural(r.entry.path), r.entry.path))

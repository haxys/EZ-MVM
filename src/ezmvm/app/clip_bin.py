"""The Timeline tab's clip bin, without widgets: what each clip shows and the order the clips are listed in."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..choreography import Project
from ..footage import FootageCatalog
from ..timeline import Timeline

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

    def tooltip(self, need: float | None) -> str:
        e = self.entry
        text = e.path + e.placed_note + ("\nUsed in the selection" if self.in_selection else "")
        if self.too_short and need is not None and e.usable is not None:
            text += f"\nToo short: {e.usable:.1f}s usable, this needs {need:.1f}s"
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


def _natural(path: str) -> list:
    """Sort key for a file name, ignoring case and reading runs of digits as numbers (clip2 before clip10)."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", Path(path).name.casefold())]


def bin_rows(entries: list[BinEntry], need: float | None = None, shape: str = "all",
             selection: set[str] | frozenset[str] = frozenset()) -> list[BinRow]:
    """The clips of one shape ("all" or one of footage.SHAPES), in the order the bin lists them.

    Clips used by the selected shot or section (`selection`) come first, then clips placed in the
    project's shots, then the rest. With `need` (seconds of footage the selected shot or slot needs),
    clips too short for it are listed after the ones that fit, except the selection's own. Within each
    group the clips are in alphabetical order by file name.
    """
    shown = [e for e in entries if shape == "all" or e.shape == shape]
    rows = [BinRow(e, need is not None and e.usable is not None and e.usable < need - 0.01, e.path in selection)
            for e in shown]
    return sorted(rows, key=lambda r: (not r.in_selection, r.too_short, not r.entry.placed,
                                       _natural(r.entry.path), r.entry.path))

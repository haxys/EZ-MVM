"""The Timeline tab's clip bin, without widgets: what each clip shows and the order the clips are listed in."""

from __future__ import annotations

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

    def tooltip(self, need: float | None) -> str:
        e = self.entry
        if self.too_short and need is not None and e.usable is not None:
            return f"{e.path}{e.placed_note}\nToo short: {e.usable:.1f}s usable, this needs {need:.1f}s"
        return e.path + e.placed_note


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


def bin_rows(entries: list[BinEntry], need: float | None = None, shape: str = "all") -> list[BinRow]:
    """The clips of one shape ("all" or one of footage.SHAPES), in the order the bin lists them.

    Clips placed in the project's shots come first, then the rest. With `need` (seconds of footage the
    selected shot or slot needs), clips too short for it are listed after the ones that fit. Within each
    group the order is the project's.
    """
    shown = [e for e in entries if shape == "all" or e.shape == shape]
    rows = [BinRow(e, need is not None and e.usable is not None and e.usable < need - 0.01) for e in shown]
    return sorted(rows, key=lambda r: (r.too_short, not r.entry.placed))  # stable: project order within groups

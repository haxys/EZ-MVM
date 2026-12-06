"""Resolves a project into a concrete timeline: sections, their beat grids, shots, slots and transitions.

The timeline is the single source of truth for both the final render and the animatic. A project can
choreograph it explicitly (`[[sections]]` with `[[sections.shots]]`), leave it to auto-fill (ezmvm.autofill:
cut every N beats, footage from the sequencer), or mix the two: explicit shots first, generated ones fill
the rest of each section. A project with no sections behaves as one section covering the whole song.

    model.py     Timeline, TimelineSection, TimelineShot, Slot, describe()
    sections.py  section bounds and beat grids
    beat_grid.py the song's beats: detected and lined up to the key beats, or a steady grid from them
    key_beats.py key beats: the first beat and later re-alignment points the beat grid is lined up to
    resolve.py   build_timeline: runs the pipeline
    pipeline.py  the resolver stages: sections -> plan -> section patterns -> transitions -> cast -> clip sync
                 -> time effects -> follows -> fit, each reading and extending one Resolution
    follows.py   continued clips
    fit.py       marks a vertical clip in a square or wide panel as invalid
    colors.py    placeholder colors
"""

from importlib import import_module
from typing import Any

from .colors import SECTION_COLORS, shade
from .model import Slot, Timeline, TimelineSection, TimelineShot, describe
from .sections import section_grid, section_specs

# The resolver and auto-fill build on the model above (auto-fill imports ezmvm.timeline.model), so they load
# on first use rather than here: importing either package first then works without an import cycle.
_LAZY = {
    "build_timeline": ".resolve",
    "clip_shape_of": "..autofill.casting", "source_clips": "..autofill.casting",
    "choose_cuts": "..autofill.cuts", "variety_cuts": "..autofill.cuts",
    "PatternFill": "..autofill.pattern_fill",
    "section_keys": "..autofill.seeding", "section_rng": "..autofill.seeding",
    "auto_layout_transition": "..autofill.transitions",
    "clip_shape": "..footage",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        value = getattr(import_module(_LAZY[name], __name__), "shape_of_size" if name == "clip_shape" else name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "SECTION_COLORS", "PatternFill", "Slot", "Timeline", "TimelineSection", "TimelineShot", "auto_layout_transition",
    "build_timeline", "choose_cuts", "clip_shape", "clip_shape_of", "describe", "section_grid", "section_keys",
    "section_rng", "section_specs", "shade", "source_clips", "variety_cuts",
]

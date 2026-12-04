"""The application layer: use cases the front ends share, with no Qt.

    document.py      ProjectDocument: the project file, open/save, unsaved-changes tracking
    media_import.py  the clip list: which dropped files to add, duplicates, removal
    clip_bin.py      the Timeline tab's clip bin: labels, usage counts, listing order
    shot_notes.py    what the inspector says about a shot and its slots
    labels.py        UI words for model settings (variety toggles)

The GUI and CLI call these; the domain packages (choreography, timeline, autofill, ...) never import them.
"""

from .clip_bin import SHAPE_FILTERS, BinEntry, BinRow, bin_entries, bin_rows
from .document import ProjectDocument
from .labels import VARIETY_LABELS, WILD_CARD_LABEL
from .shot_notes import clock, shot_summary, slot_notes
from .media_import import ClipImport, clip_index, clips_to_remove, collect_media, filter_exts, plan_clip_import

__all__ = ["SHAPE_FILTERS", "BinEntry", "BinRow", "ClipImport", "ProjectDocument", "VARIETY_LABELS", "WILD_CARD_LABEL", "clip_index", "clips_to_remove",
           "collect_media", "filter_exts", "bin_entries", "bin_rows", "clock", "plan_clip_import", "shot_summary", "slot_notes"]

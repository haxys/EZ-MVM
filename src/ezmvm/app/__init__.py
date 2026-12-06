"""The application layer: use cases the front ends share, with no Qt.

    document.py      ProjectDocument: the project file, open/save, unsaved-changes tracking
    media_import.py  the clip list: which dropped files to add, duplicates, removal
    clip_bin.py      the Timeline tab's clip bin: labels, usage counts, listing order
    shot_notes.py    what the inspector says about a shot and its slots
    preview_audio.py what the Timeline tab plays: the song, or a cached mix with clip sound
    labels.py        UI words for model settings (variety toggles)
    section_suggestions.py  auto sections as table rows
    export.py        export the timeline to another editor's format (OpenTimelineIO for Kdenlive, ...)

The GUI and CLI call these; the domain packages (choreography, timeline, autofill, ...) never import them.
"""

from .clip_bin import (SHAPE_FILTERS, BinEntry, BinRow, bin_entries, bin_rows, drop_misfits, selection_clips,
                       selection_panel_shape)
from .document import ProjectDocument
from .export import ExportResult, default_export_path, export_project, exporter_for, exporters
from .labels import VARIETY_LABELS, WILD_CARD_LABEL
from .preview_audio import PreviewAudio, wants_clip_sound
from .shot_notes import clock, shot_summary, slot_notes
from .section_suggestions import SUGGESTION_COLUMNS, suggestion_rows
from .media_import import ClipImport, clip_index, clips_to_remove, collect_media, filter_exts, plan_clip_import

__all__ = ["SHAPE_FILTERS", "BinEntry", "BinRow", "ClipImport", "ProjectDocument", "VARIETY_LABELS", "WILD_CARD_LABEL", "clip_index", "clips_to_remove",
           "collect_media", "filter_exts", "bin_entries", "bin_rows", "selection_clips", "selection_panel_shape", "drop_misfits", "clock", "plan_clip_import", "PreviewAudio", "wants_clip_sound", "shot_summary", "slot_notes",
           "SUGGESTION_COLUMNS", "suggestion_rows", "ExportResult", "default_export_path", "export_project", "exporter_for",
           "exporters"]

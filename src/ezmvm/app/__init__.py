"""The application layer: use cases the front ends share, with no Qt.

    document.py      ProjectDocument: the project file, open/save, unsaved-changes tracking
    media_import.py  the clip bin: which dropped files to add, duplicates, removal
    labels.py        UI words for model settings (variety toggles)

The GUI and CLI call these; the domain packages (choreography, timeline, autofill, ...) never import them.
"""

from .document import ProjectDocument
from .labels import VARIETY_LABELS, WILD_CARD_LABEL
from .media_import import ClipImport, clip_index, clips_to_remove, collect_media, filter_exts, plan_clip_import

__all__ = ["ClipImport", "ProjectDocument", "VARIETY_LABELS", "WILD_CARD_LABEL", "clip_index", "clips_to_remove",
           "collect_media", "filter_exts", "plan_clip_import"]

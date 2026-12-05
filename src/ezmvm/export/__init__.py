"""Timeline export: the resolved timeline flattened into an edit list (tracks of cuts, dissolves, markers) that
exporter plugins (group `ezmvm.exporters`) write as another editor's project file.

    model.py  EditList, Track, Cut, Marker
    build.py  edit_list(project, timeline, song, intro): the flattening, and what it can't carry over
"""

from .build import DISSOLVES, IntroMedia, SongMedia, edit_list
from .model import Cut, EditList, Marker, Track

__all__ = ["DISSOLVES", "Cut", "EditList", "IntroMedia", "Marker", "SongMedia", "Track", "edit_list"]

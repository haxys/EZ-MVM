"""What the Timeline tab plays: the song, or a preview mix when slots ask for their clip's own sound."""

from __future__ import annotations

import hashlib
import tempfile
from contextlib import nullcontext
from pathlib import Path
from typing import Callable, ContextManager

from ..choreography import Project
from ..render import clip_sounds, preview_mix
from ..timeline import Timeline


def wants_clip_sound(project: Project) -> bool:
    """Does any slot of the project's own shots ask to play its clip's sound?"""
    return any(sl.audio for sec in project.sections for sh in sec.shots for sl in sh.slots)


class PreviewAudio:
    """Picks the file to play and where output time 0 is in it. Mixes are cached in a temporary folder
    (one at a time) and rebuilt only when the song, its trim or the clip sounds change."""

    def __init__(self, mix: Callable[[Project, Timeline, Path], object] = preview_mix) -> None:
        self._mix = mix
        self._dir: tempfile.TemporaryDirectory | None = None

    def source(self, song: str, project: Project, footage_timeline: Callable[[], Timeline],
               busy: Callable[[], ContextManager] = nullcontext) -> tuple[str, float]:
        """(path, offset). `footage_timeline` resolves the project with footage (only called when a slot
        wants clip sound); `busy` wraps the mixing, e.g. to show a wait cursor. Errors propagate."""
        song_only = song, max(0.0, project.audio.start)
        if not wants_clip_sound(project):
            return song_only
        tl = footage_timeline()
        sounds = clip_sounds(tl)
        if not sounds:
            return song_only
        a = project.audio
        key = repr((song, a.start, a.end, a.fade_out, a.duck, [tuple(vars(x).values()) for x in sounds]))
        if self._dir is None:
            self._dir = tempfile.TemporaryDirectory(prefix="ezmvm-preview-")
        folder = Path(self._dir.name)
        out = folder / f"preview_{hashlib.sha1(key.encode()).hexdigest()[:16]}.wav"
        if not out.exists():
            with busy():
                for old in folder.glob("preview_*"):
                    old.unlink(missing_ok=True)
                self._mix(project, tl, out)
        return str(out), 0.0

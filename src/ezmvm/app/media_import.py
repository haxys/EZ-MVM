"""Bringing files into a project's clip bin: which dropped files count, and which are already there."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from ..choreography import Clip, Project


def filter_exts(file_filter: str) -> set[str]:
    """The extensions named in a file dialog filter's first group, e.g. {".mp3", ".wav"}."""
    return {e.lower() for e in re.findall(r"\*(\.\w+)", file_filter.split(";;")[0])}


def collect_media(paths: list[str], exts: set[str]) -> tuple[list[str], list[str]]:
    """Expand dropped paths into files with a wanted extension. Folders are searched (with subfolders, in name
    order). Returns (accepted, skipped); skipped lists files with another extension."""
    accepted, skipped = [], []
    for raw in paths:
        p = Path(raw)
        files = sorted((f for f in p.rglob("*") if f.is_file()), key=lambda f: str(f).lower()) if p.is_dir() else [p]
        for f in files:
            if f.suffix.lower() in exts:
                accepted.append(str(f))
            elif not p.is_dir():  # files that merely sit in a dropped folder aren't worth reporting
                skipped.append(str(f))
    return accepted, skipped


def _key(base_dir: Path, path: str) -> str:
    return str(Project(base_dir=base_dir).resolve(path).resolve())


@dataclass
class ClipImport:
    """What a drop of files on the clip bin adds: new clips, and what was left out and why."""

    new: list[str] = field(default_factory=list)
    duplicates: int = 0
    skipped: list[str] = field(default_factory=list)

    def message(self) -> str:
        if not self.new and not self.duplicates and not self.skipped:
            return "No video files found in what was dropped."
        n = len(self.new)
        msg = f"Added {n} clip{'s' if n != 1 else ''}."
        if self.duplicates:
            msg += f" {self.duplicates} already in the list."
        if self.skipped:
            names = ", ".join(Path(p).name for p in self.skipped[:3]) + ("…" if len(self.skipped) > 3 else "")
            k = len(self.skipped)
            msg += f" Skipped {k} non-video file{'s' if k != 1 else ''}: {names}"
        return msg


def plan_clip_import(paths: list[str], exts: set[str], clips: Sequence[Clip], base_dir: Path) -> ClipImport:
    """Expand `paths` (files and folders) into the videos to add, leaving out ones already among `clips`."""
    videos, skipped = collect_media(paths, exts)
    have = {_key(base_dir, c.path) for c in clips}
    result = ClipImport(skipped=skipped)
    for v in videos:
        key = str(Path(v).resolve())
        if key in have:
            result.duplicates += 1
        else:
            have.add(key)
            result.new.append(v)
    return result


def clip_index(clips: Sequence[Clip], path: str, base_dir: Path) -> int | None:
    """Where the clip with this (absolute or project-relative) path sits in `clips`, if it does."""
    target = str(Path(path).resolve())
    return next((i for i, c in enumerate(clips) if _key(base_dir, c.path) == target), None)


def clips_to_remove(clips: Sequence[Clip], paths: list[str], base_dir: Path) -> list[int]:
    """Indices of the clips whose files are among `paths`, last first (safe to delete in that order)."""
    targets = {str(Path(p).resolve()) for p in paths}
    return [i for i in reversed(range(len(clips))) if _key(base_dir, clips[i].path) in targets]

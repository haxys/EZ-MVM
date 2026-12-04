"""The open project as a document: where it lives on disk, and whether it has unsaved changes."""

from __future__ import annotations

from pathlib import Path

from ..choreography import Project
from ..storage import load_project, project_to_dict, save_project


class ProjectDocument:
    """Tracks the project file and the state it was last saved (or opened) in. Holds no widgets."""

    APP_NAME = "EZ Music Video Maker"

    def __init__(self) -> None:
        self.path: Path | None = None
        self._saved: dict | None = None

    @property
    def title(self) -> str:
        """Window title; `[*]` is where a front end shows its unsaved-changes mark."""
        return f"{self.path.name if self.path else 'Untitled'}[*] - {self.APP_NAME}"

    @staticmethod
    def snapshot(project: Project) -> dict | None:
        """The project as it would be saved, or None when a half-finished edit can't be serialised."""
        try:
            return project_to_dict(project)
        except Exception:
            return None

    def mark_clean(self, project: Project | None) -> None:
        """Remember `project` as the saved state (None: it can't be read right now)."""
        self._saved = None if project is None else self.snapshot(project)

    def is_modified(self, project: Project | None) -> bool | None:
        """True or False, or None when the project can't be compared right now (leave the mark as it is)."""
        state = None if project is None else self.snapshot(project)
        return None if state is None else state != self._saved

    def open(self, path: str | Path) -> Project:
        """Load the project at `path`. The caller marks it clean once its view shows it."""
        project = load_project(path)
        self.path = Path(path)
        return project

    def save(self, project: Project, path: str | Path) -> None:
        """Write `project` to `path`; it becomes the document's file and its clean state."""
        save_project(project, path)
        self.path = Path(path)
        self.mark_clean(project)

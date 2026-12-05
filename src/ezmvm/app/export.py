"""Export a project's timeline to another editor's format (the use case behind `ezmvm export` and the GUI's
Export button)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..choreography import Project
from ..export import IntroMedia, SongMedia, edit_list
from ..plugins import Exporter, PluginError, Registry, default_registry

DEFAULT_FORMAT = "otio"


@dataclass
class ExportResult:
    path: Path
    format: str
    shots: int
    notes: list[str] = field(default_factory=list)  # what didn't carry over

    def message(self) -> str:
        lines = [f"Exported {self.shots} shots to {self.path}."]
        if self.notes:
            lines += ["", "Not carried over:"] + [f"- {n}" for n in self.notes]
        return "\n".join(lines)


def exporters(registry: Registry | None = None) -> list[Exporter]:
    """Every installed exporter, the default first."""
    reg = registry or default_registry()
    names = sorted(reg.names("exporters"), key=lambda n: (n != DEFAULT_FORMAT, n))
    return [reg.create("exporters", n) for n in names]


def exporter_for(path: Path, fmt: str | None = None, registry: Registry | None = None) -> Exporter:
    """The exporter named `fmt`, else the one whose suffix matches `path`, else the default."""
    reg = registry or default_registry()
    if fmt:
        return reg.create("exporters", fmt)
    for ex in exporters(reg):
        if ex.suffix and path.suffix.lower() == ex.suffix:
            return ex
    return reg.create("exporters", DEFAULT_FORMAT)


def default_export_path(project: Project, exporter: Exporter) -> Path:
    """Next to the rendered video, with the format's extension."""
    return project.resolve(project.output.path).with_suffix(exporter.suffix)


def export_project(project: Project, path: Path | str, fmt: str | None = None,
                   registry: Registry | None = None) -> ExportResult:
    """Resolve the timeline (as a render would) and write it to `path`. Raises PluginError or RuntimeError when the
    format is unknown or can't run here, ValueError when the project has no song."""
    from ..media import probe
    from ..render import Renderer
    from ..song import audio_window

    reg = registry or default_registry()
    path = Path(path)
    exporter = exporter_for(path, fmt, reg)
    why = exporter.unavailable()
    if why:
        raise RuntimeError(why)
    if exporter.suffix and not path.suffix:
        path = path.with_suffix(exporter.suffix)

    tl = Renderer(project, registry=reg).timeline()
    song_path, song_start, _ = audio_window(project)
    intro = None
    if project.intro:
        ipath = project.resolve(project.intro.path)
        exists = ipath.exists()
        if project.intro.is_image or not exists:
            duration = project.intro.duration
        else:
            duration = probe(ipath).duration or project.intro.duration
        intro = IntroMedia(ipath, duration, project.intro.is_image, exists)
    name = project.resolve(project.output.path).stem
    edit = edit_list(project, tl, SongMedia(song_path, song_start), intro, name=name, registry=reg)
    notes = edit.dropped + exporter.write(edit, path)
    return ExportResult(path, exporter.name, len(tl.shots), notes)


__all__ = ["DEFAULT_FORMAT", "ExportResult", "PluginError", "default_export_path", "export_project", "exporter_for",
           "exporters"]

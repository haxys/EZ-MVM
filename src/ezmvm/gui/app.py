"""PySide6 front end. It only edits a `Project` and hands it to the same Renderer the CLI uses."""

from __future__ import annotations

import copy
import logging
import sys
import threading
from pathlib import Path

try:
    from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
    from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
    from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                                   QPlainTextEdit, QProgressBar, QPushButton, QTabWidget, QVBoxLayout, QWidget)
except ImportError as exc:  # pragma: no cover
    raise SystemExit("The GUI needs PySide6. Re-run the install script, or: uv sync --extra gui") from exc

from ezmvm.app import (VARIETY_LABELS, ProjectDocument, clip_index, clips_to_remove, collect_media, filter_exts,  # noqa: F401
                       plan_clip_import)
from ezmvm.choreography import Clip, Project
from ezmvm.media import Cancelled
from ezmvm.plugins import default_registry
from ezmvm.gui.widgets import (AUDIO_FILTER, DROP_STYLE, IMAGE_FILTER, PROJECT_FILTER, VIDEO_FILTER,  # noqa: F401
                               ClipList, DropLineEdit, FilePicker, local_paths, scrolling)
from ezmvm.gui.settings_tabs import RESOLUTIONS, EditTab, ExtrasTab, MediaTab, OutputTab, select_data  # noqa: F401
from ezmvm.scenes import VIDEO_EXTS




class RenderWorker(QObject):
    progress = Signal(float, str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, project: Project, animatic: bool = False) -> None:
        super().__init__()
        self.project = project
        self.animatic = animatic
        self.cancel = threading.Event()

    def run(self) -> None:
        from ezmvm.render import Renderer
        try:
            out = Renderer(self.project, on_progress=lambda p: self.progress.emit(p.fraction, p.stage),
                           cancel=self.cancel, animatic=self.animatic).render()
            self.finished.emit(str(out))
        except Cancelled:
            self.failed.emit("Render cancelled.")
        except Exception as exc:
            self.failed.emit(str(exc))


class _LogSignals(QObject):
    message = Signal(str)


class LogHandler(logging.Handler):
    """Hands log records to the window's log view (through a signal, so any thread may log)."""

    def __init__(self) -> None:
        super().__init__()
        self._signals = _LogSignals()
        self.message = self._signals.message

    def emit(self, record: logging.LogRecord) -> None:
        self.message.emit(self.format(record))


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.resize(1180, 760)
        self.registry = default_registry()
        self.document = ProjectDocument()
        self.base_dir = Path.cwd()
        self._thread: QThread | None = None
        self._worker: RenderWorker | None = None

        from ezmvm.gui.timeline_editor import TimelineEditor

        self.timeline = TimelineEditor(self.registry, base=lambda: self._loaded, current=self.project_from_widgets,
                                       add_clips=self.add_clip_paths, remove_clips=self.remove_clip_paths,
                                       mark_beats=self.mark_beats_for)
        self.timeline.analysed.connect(self._show_analysis)
        tabs = QTabWidget()
        self.tabs = tabs
        self.media = MediaTab(on_drop=self.drop_clip_paths, on_add=self._add_clips, on_beats=self.open_clip_beats,
                              on_split=self.open_scene_split)
        self.edit = EditTab(self.registry, on_patterns=self.edit_patterns)
        self.output = OutputTab()
        self.extras = ExtrasTab(frame_height=self.output.frame_height)
        self.output.resolution_changed.connect(self.extras.update_credits_hint)
        self.settings_tabs = (self.media, self.edit, self.extras, self.output)
        self.clip_list = self.media.clip_list
        tabs.addTab(scrolling(self.media), "Music && clips")
        tabs.addTab(self.timeline, "Timeline")
        tabs.addTab(scrolling(self.edit), "Beats && transitions")
        tabs.addTab(scrolling(self.extras), "Intro, watermark, credits")
        tabs.addTab(scrolling(self.output), "Output")

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.status = QLabel("Ready.")
        self.log_view = QPlainTextEdit(readOnly=True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setFixedHeight(110)

        new_btn = QPushButton("New project", toolTip="Start an empty project with default settings")
        new_btn.clicked.connect(lambda: self.new_project())
        open_btn, save_btn = QPushButton("Open project…"), QPushButton("Save project")
        save_as_btn = QPushButton("Save as…")
        open_btn.clicked.connect(lambda: self.open_project())
        save_btn.clicked.connect(self.save_project)
        save_as_btn.clicked.connect(self.save_project_as)
        for keys, slot in ((QKeySequence.StandardKey.New, lambda: self.new_project()),
                           (QKeySequence.StandardKey.Open, lambda: self.open_project()), (QKeySequence.StandardKey.Save, self.save_project),
                           (QKeySequence("Ctrl+Shift+S"), self.save_project_as)):  # Windows has no SaveAs default
            act = QAction(self, shortcut=QKeySequence(keys))
            act.triggered.connect(slot)
            self.addAction(act)
        self.analyse_btn = QPushButton("Detect beats", objectName="detect_beats")
        self.analyse_btn.setToolTip("Analyse the song: its tempo (Beats tab) and the Timeline's beats, lined up to "
                                    "the key beats. The Timeline analyses the song by itself when first opened; "
                                    "afterwards this reads Re-detect beats and rebuilds the analysis.")
        self.analyse_btn.clicked.connect(self.analyse)
        self.animatic_btn = QPushButton("Preview animatic")
        self.animatic_btn.setToolTip("Quick low-res render: color fields instead of footage, with beats, "
                                     "sections and transitions marked. Needs only the song.")
        self.animatic_btn.clicked.connect(lambda: self.start_render(animatic=True))
        self.render_btn = QPushButton("Render video")
        self.render_btn.setDefault(True)
        self.render_btn.clicked.connect(lambda: self.start_render())
        self.export_btn = QPushButton("Export to editor…")
        self.export_btn.setToolTip("Save the timeline for another video editor: cuts, in-points, the song, "
                                   "dissolves and section guides. Kdenlive 25.04+: File > Import > OpenTimelineIO.")
        self.export_btn.clicked.connect(lambda: self.export_timeline())
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_render)

        buttons = QHBoxLayout()
        for b in (new_btn, open_btn, save_btn, save_as_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        for b in (self.analyse_btn, self.animatic_btn, self.export_btn, self.render_btn, self.cancel_btn):
            buttons.addWidget(b)

        tabs.currentChanged.connect(lambda i: self.timeline.reload() if tabs.widget(i) is self.timeline else None)

        root = QWidget()
        lay = QVBoxLayout(root)
        lay.addWidget(tabs, 1)
        lay.addLayout(buttons)
        lay.addWidget(self.progress)
        lay.addWidget(self.status)
        lay.addWidget(self.log_view)
        self.setCentralWidget(root)

        self._log_handler = LogHandler()
        self._log_handler.setFormatter(logging.Formatter("%(message)s"))
        self._log_handler.message.connect(self.log_view.appendPlainText)
        logging.getLogger("ezmvm").addHandler(self._log_handler)
        logging.getLogger("ezmvm").setLevel(logging.INFO)
        for err in self.registry.load_errors:
            self.log_view.appendPlainText(f"warning: {err}")

        self.load_into_widgets(Project())
        self._mark_clean()
        # Edits come from many widgets and the timeline, so compare against the saved state instead of wiring each.
        self._dirty_timer = QTimer(self, interval=1000)
        self._dirty_timer.timeout.connect(self._check_modified)
        self._dirty_timer.start()

    def edit_patterns(self, *_, dialog=None) -> bool:
        from ezmvm.gui.pattern_editor import PatternsDialog

        dlg = dialog or PatternsDialog(self._loaded, self.registry, self)
        if dialog is None and dlg.exec() != PatternsDialog.DialogCode.Accepted:
            return False
        try:
            dlg.save_library()
        except OSError as exc:
            QMessageBox.critical(self, "Could not save your patterns library", str(exc))
            return False
        self._loaded.patterns = dlg.project_patterns
        self._loaded.variety.patterns = dlg.pool
        problems = dlg.problems_found()
        self.status.setText("Patterns saved." + (f" Not usable until fixed: {problems[0]}" if problems else ""))
        self._check_modified()
        if self.tabs.currentWidget() is self.timeline:
            self.timeline.reload()
        return True

    def add_clip_paths(self, paths: list[str], row: int | None = None) -> None:
        self.clip_list.insert_clips([Clip(path=p) for p in paths], row)

    def drop_clip_paths(self, paths: list[str], row: int | None = None) -> None:
        """Import video files and folders dropped on the clip list, skipping non-videos and clips already in it."""
        result = plan_clip_import(paths, VIDEO_EXTS, self.clips(), self.base_dir)
        self.add_clip_paths(result.new, row)
        self.status.setText(result.message())

    def clips(self) -> list[Clip]:
        return self.clip_list.clips()

    def clip_at(self, row: int) -> Clip:
        return self.clip_list.clip_at(row)

    def open_clip_beats(self, row: int | None = None):
        """Open the beat-marking dialog on a clip (default: the selected one), with every clip one click away."""
        if not self.clip_list.count():
            QMessageBox.information(self, "No clips", "Add some clips first.")
            return None
        if row is None:
            row = self.clip_list.currentRow() if self.clip_list.currentRow() >= 0 else 0
        from ezmvm.gui.clip_beats import ClipBeatsDialog
        base = Project(base_dir=self.base_dir)
        dlg = ClipBeatsDialog(self, self.clips(), row, resolve=base.resolve, on_split=self._clip_split)

        def accepted():
            for i, clip in enumerate(dlg.clips()):
                if i < self.clip_list.count():
                    self.clip_list.set_clip(i, clip)
            if self.tabs.currentWidget() is self.timeline:
                self.timeline.refresh()
        dlg.accepted.connect(accepted)
        dlg.open()
        return dlg

    def _clip_split(self, row: int, parts: list[Clip]) -> None:
        """A clip was cut into parts in the beats dialog: they take its place in the list."""
        self.clip_list.remove_rows([row])
        self.clip_list.insert_clips(parts, row)
        if self.tabs.currentWidget() is self.timeline:
            self.timeline.refresh()

    def mark_beats_for(self, path: str):
        """Open the dialog on the clip with this (absolute) path, e.g. from the timeline's clip bin."""
        i = clip_index(self.clips(), path, self.base_dir)
        return None if i is None else self.open_clip_beats(i)

    def remove_clip_paths(self, paths: list[str]) -> None:
        self.clip_list.remove_rows(clips_to_remove(self.clips(), paths, self._loaded.base_dir))

    def open_scene_split(self):
        from ezmvm.gui.scene_split import SceneSplitDialog
        dlg = SceneSplitDialog(self, detectors=self.registry.names("scene_detectors"), on_clips=self.add_clip_paths)
        dlg.open()
        return dlg

    def _add_clips(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add clips", str(self.base_dir), VIDEO_FILTER)
        self.add_clip_paths(paths)

    # ------------------------------------------------------------------ project <-> widgets
    def load_into_widgets(self, p: Project) -> None:
        self.base_dir = p.base_dir
        for tab in self.settings_tabs:
            tab.load(p)
        self._loaded = p
        self.extras.update_credits_hint()
        self.timeline.reset()
        if self.tabs.currentWidget() is self.timeline:
            self.timeline.reload()

    def project_from_widgets(self) -> Project:
        base = self._loaded
        p = copy.deepcopy(base)  # keeps settings the GUI doesn't expose (seeds, plugin options, ...)
        p.base_dir = self.base_dir
        for tab in self.settings_tabs:
            tab.store(p, base)
        return p

    _select = staticmethod(select_data)

    # ------------------------------------------------------------------ actions
    @property
    def project_path(self) -> Path | None:
        return self.document.path

    def new_project(self, ask=None) -> bool:
        """Start over with an empty project and default settings, after offering to save unsaved changes.
        `ask` (for tests) stands in for the Save / Discard / Cancel question."""
        if not self._changes_handled(ask):
            return False
        self.document.path = None
        self.load_into_widgets(Project())
        self.edit.bpm_label.setText("Not analysed yet.")
        self._mark_clean()
        self.status.setText("New project.")
        return True

    def _changes_handled(self, ask=None) -> bool:
        """True if there are no unsaved changes, or the user saved or discarded them (False: cancelled)."""
        if not self.document.is_modified(self._widgets_project()):
            return True
        answer = (ask or self._ask_unsaved)()
        if answer == QMessageBox.StandardButton.Save:
            return self.save_project()
        return answer == QMessageBox.StandardButton.Discard

    def _ask_unsaved(self) -> QMessageBox.StandardButton:
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(self, "Unsaved changes", "Save the changes to this project first?",
                                    buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)

    def closeEvent(self, event) -> None:
        if self._changes_handled():
            event.accept()
        else:
            event.ignore()

    def open_project(self, path: str | None = None, ask=None) -> None:
        """Open a project file (asking which, unless `path` is given), after offering to save unsaved changes."""
        if not self._changes_handled(ask):
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open project", str(self.base_dir), PROJECT_FILTER)
        if not path:
            return
        try:
            self.load_into_widgets(self.document.open(path))
        except Exception as exc:
            QMessageBox.critical(self, "Could not open project", str(exc))
            return
        self._mark_clean()

    def save_project(self) -> bool:
        """Save to the project's file; only ask where for a project that has never been saved or opened."""
        if self.project_path is None:
            return self.save_project_as()
        return self._write_project(self.project_path)

    def save_project_as(self) -> bool:
        start = str(self.project_path or self.base_dir / "project.toml")
        path, _ = QFileDialog.getSaveFileName(self, "Save project as", start, PROJECT_FILTER)
        return bool(path) and self._write_project(Path(path))

    def _write_project(self, path: Path) -> bool:
        try:
            tl = self.timeline.tl
            if tl is not None:
                from ezmvm.patterns import embed_used
                embed_used(self._loaded, tl)  # library patterns it uses travel with the project
            self.document.save(self.project_from_widgets(), path)
        except Exception as exc:
            QMessageBox.critical(self, "Could not save project", str(exc))
            return False
        self._show_clean()
        self.status.setText(f"Saved {path}")
        return True

    def _widgets_project(self) -> Project | None:
        try:
            return self.project_from_widgets()
        except Exception:  # a half-edited widget shouldn't break the title bar
            return None

    def _mark_clean(self) -> None:
        self.document.mark_clean(self._widgets_project())
        self._show_clean()

    def _show_clean(self) -> None:
        self.setWindowTitle(self.document.title)
        self.setWindowModified(False)

    def _check_modified(self) -> None:
        modified = self.document.is_modified(self._widgets_project())
        if modified is not None:
            self.setWindowModified(modified)

    def analyse(self) -> None:
        """Detect (or re-detect) the song's beats: one analysis, shared by the Beats tab and the Timeline."""
        self.timeline.reload(force=True)
        if self.timeline.analysis is None and self.project_from_widgets().audio.path:
            QMessageBox.warning(self, "Beat detection failed", self.timeline.canvas.message)

    def _show_analysis(self, song) -> None:
        """After every analysis: the tempo on the Beats tab, and Detect beats becomes Re-detect beats."""
        self.analyse_btn.setText("Re-detect beats" if song is not None else "Detect beats")
        if song is None:
            self.edit.bpm_label.setText("Not analysed yet.")
        elif song.bpm is not None:
            cuts = max(1, len(song.beats) // max(1, self._loaded.beats.every))
            self.edit.bpm_label.setText(f"~{song.bpm:.1f} BPM, {len(song.beats)} beats, about {cuts} cuts")
        else:
            self.edit.bpm_label.setText("No clear beat found. Try the 'fixed' detector.")

    def export_timeline(self, path: str | None = None, fmt: str | None = None):
        """Ask where (unless `path` is given) and write the timeline for another editor. Returns the ExportResult,
        or None if nothing was written."""
        from ezmvm.app import default_export_path, export_project, exporters
        p = self.project_from_widgets()
        problems = p.validate()
        if problems:
            QMessageBox.warning(self, "Not ready to export", "\n".join(problems))
            return None
        if path is None:
            usable = [ex for ex in exporters(self.registry) if ex.unavailable() is None]
            if not usable:
                why = next((ex.unavailable() for ex in exporters(self.registry)), None) or "No export formats installed."
                QMessageBox.warning(self, "Can't export", why)
                return None
            filters = {f"{ex.label} (*{ex.suffix})": ex.name for ex in usable}
            start = str(default_export_path(p, usable[0]))
            path, chosen = QFileDialog.getSaveFileName(self, "Export timeline", start, ";;".join(filters))
            if not path:
                return None
            fmt = filters.get(chosen, fmt)
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            result = export_project(p, Path(path), fmt, self.registry)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Export failed", str(exc))
            return None
        QApplication.restoreOverrideCursor()
        self.status.setText(f"Exported: {result.path}")
        self.log_view.appendPlainText(result.message())
        if QApplication.platformName() != "offscreen":
            QMessageBox.information(self, "Timeline exported", result.message())
        return result

    def start_render(self, animatic: bool = False) -> None:
        p = self.project_from_widgets()
        problems = p.validate(animatic=animatic)
        if problems:
            QMessageBox.warning(self, "Not ready to render", "\n".join(problems))
            return
        self._thread = QThread(self)
        self._worker = RenderWorker(p, animatic=animatic)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        for sig in (self._worker.finished, self._worker.failed):
            sig.connect(self._thread.quit)
        self._set_busy(True)
        self._thread.start()

    def cancel_render(self) -> None:
        if self._worker:
            self._worker.cancel.set()
            self.status.setText("Cancelling…")

    def _set_busy(self, busy: bool) -> None:
        self.render_btn.setEnabled(not busy)
        self.animatic_btn.setEnabled(not busy)
        self.analyse_btn.setEnabled(not busy)
        self.export_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        if busy:
            self.progress.setValue(0)

    def _on_progress(self, frac: float, stage: str) -> None:
        self.progress.setValue(int(frac * 1000))
        self.status.setText({"analyse": "Finding the beat…", "shots": "Cutting clips…",
                             "join": "Joining shots…", "final": "Assembling the video…"}.get(stage, stage))

    def _on_finished(self, path: str) -> None:
        self._set_busy(False)
        self.status.setText(f"Done: {path}")
        if self._worker is not None and self._worker.animatic and not QApplication.platformName() == "offscreen":
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))  # play it in the system's video player

    def _on_failed(self, msg: str) -> None:
        self._set_busy(False)
        self.status.setText("Render failed." if msg != "Render cancelled." else msg)
        if msg != "Render cancelled.":
            QMessageBox.critical(self, "Render failed", msg)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    app = QApplication.instance() or QApplication(sys.argv[:1])
    win = MainWindow()
    if argv:
        win.open_project(argv[0])
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

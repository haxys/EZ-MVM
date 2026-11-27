"""'Split videos into scenes' dialog: the GUI face of `ezmvm split` (same core, ezmvm.scenes.batch_split)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ezmvm.media import Cancelled
from ezmvm.scenes import SplitOptions, VideoResult, batch_split, check_folders


class FolderPicker(QWidget):
    def __init__(self, caption: str) -> None:
        super().__init__()
        self.caption = caption
        self.edit = QLineEdit()
        btn = QPushButton("Browse…")
        btn.clicked.connect(self._browse)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(btn)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, self.caption, self.edit.text())
        if path:
            self.edit.setText(path)

    def text(self) -> str:
        return self.edit.text().strip()


class SplitWorker(QObject):
    progress = Signal(float, str)
    finished = Signal(list)
    failed = Signal(str)

    def __init__(self, src: str, dst: str, options: SplitOptions) -> None:
        super().__init__()
        self.src, self.dst, self.options = src, dst, options
        self.cancel = threading.Event()

    def run(self) -> None:
        try:
            self.finished.emit(batch_split(self.src, self.dst, self.options,
                                           on_progress=self.progress.emit, cancel=self.cancel))
        except Cancelled:
            self.failed.emit("Cancelled.")
        except Exception as exc:
            self.failed.emit(str(exc))


class SceneSplitDialog(QDialog):
    """Pick an input and output folder, tune detection, run. Optionally add the clips to the project."""

    def __init__(self, parent=None, detectors: list[str] | None = None, on_clips=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Split videos into scenes")
        self.resize(640, 480)
        self.on_clips = on_clips
        self._thread: QThread | None = None
        self._worker: SplitWorker | None = None
        self.results: list[VideoResult] = []

        self.src = FolderPicker("Folder of source videos")
        self.dst = FolderPicker("Folder for the scene clips")
        self.detector = QComboBox()
        self.detector.addItems(detectors or ["adaptive"])
        self.detector.setCurrentText("adaptive")
        self.threshold = self._spin(1.2, 10.0, 3.0, 0.1, "How far above nearby frames a change must be. "
                                                         "Lower finds more cuts (and more false ones).")
        self.min_length = self._spin(0.1, 10.0, 0.6, 0.1, "Scenes shorter than this merge into the next one.",
                                     " s")
        self.fast = QCheckBox("Fast (stream copy)")
        self.fast.setToolTip("Lossless and much faster, but each cut snaps to the next keyframe, so a clip can "
                             "start late and end with a few frames of the next scene.")
        self.recursive = QCheckBox("Include sub-folders")
        self.overwrite = QCheckBox("Redo videos already split")
        self.add_to_project = QCheckBox("Add the clips to this project")
        self.add_to_project.setChecked(on_clips is not None)
        self.add_to_project.setVisible(on_clips is not None)

        form = QFormLayout()
        form.addRow("Videos in", self.src)
        form.addRow("Clips to", self.dst)
        form.addRow("Detector", self.detector)
        form.addRow("Sensitivity", self.threshold)
        form.addRow("Shortest scene", self.min_length)
        opts = QHBoxLayout()
        for w in (self.fast, self.recursive, self.overwrite):
            opts.addWidget(w)
        opts.addStretch(1)
        form.addRow("", opts)
        form.addRow("", self.add_to_project)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.status = QLabel("Detects the hard cuts already in each video and saves every scene as its own clip.")
        self.status.setWordWrap(True)
        self.log = QPlainTextEdit(readOnly=True)

        self.buttons = QDialogButtonBox()
        self.preview_btn = self.buttons.addButton("Preview cuts", QDialogButtonBox.ActionRole)
        self.run_btn = self.buttons.addButton("Split", QDialogButtonBox.AcceptRole)
        self.cancel_btn = self.buttons.addButton("Cancel", QDialogButtonBox.ActionRole)
        self.close_btn = self.buttons.addButton(QDialogButtonBox.Close)
        self.cancel_btn.setEnabled(False)
        self.preview_btn.clicked.connect(lambda: self.start(dry_run=True))
        self.run_btn.clicked.connect(lambda: self.start())
        self.cancel_btn.clicked.connect(self.stop)
        self.close_btn.clicked.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.bar)
        lay.addWidget(self.status)
        lay.addWidget(self.log, 1)
        lay.addWidget(self.buttons)

    @staticmethod
    def _spin(lo, hi, val, step, tip, suffix="") -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setDecimals(2)
        s.setValue(val)
        s.setSuffix(suffix)
        s.setToolTip(tip)
        return s

    def options(self, dry_run: bool = False) -> SplitOptions:
        det_opts = {"min_length": self.min_length.value()}
        if self.detector.currentText() == "adaptive":
            det_opts["threshold"] = self.threshold.value()
        return SplitOptions(detector=self.detector.currentText(), detector_options=det_opts,
                            accurate=not self.fast.isChecked(), recursive=self.recursive.isChecked(),
                            overwrite=self.overwrite.isChecked(), dry_run=dry_run)

    def start(self, dry_run: bool = False) -> None:
        try:
            check_folders(self.src.text(), self.dst.text())
        except (ValueError, FileNotFoundError) as exc:
            QMessageBox.warning(self, "Check the folders", str(exc))
            return
        self._dry = dry_run
        self.log.clear()
        self._thread = QThread(self)
        self._worker = SplitWorker(self.src.text(), self.dst.text(), self.options(dry_run))
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        for sig in (self._worker.finished, self._worker.failed):
            sig.connect(self._thread.quit, Qt.DirectConnection)  # stop even while the GUI thread is blocked
        self._busy(True)
        self._thread.start()

    def stop(self) -> None:
        if self._worker:
            self._worker.cancel.set()
            self.status.setText("Cancelling…")

    def wait(self, ms: int = 120000) -> bool:
        """Block until the current run ends and its results are shown (for tests and for closing)."""
        if not self._thread:
            return True
        deadline = time.monotonic() + ms / 1000
        while not self._thread.wait(50):
            QCoreApplication.processEvents()
            if time.monotonic() > deadline:
                return False
        QCoreApplication.processEvents()  # deliver the finished/failed signal
        return True

    def _busy(self, busy: bool) -> None:
        for b in (self.preview_btn, self.run_btn, self.close_btn):
            b.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        if busy:
            self.bar.setValue(0)

    def _on_progress(self, frac: float, msg: str) -> None:
        self.bar.setValue(int(frac * 1000))
        self.status.setText(msg)

    def _on_finished(self, results: list) -> None:
        self._busy(False)
        self.bar.setValue(1000)
        self.results = results
        clips: list[str] = []
        failed = 0
        for r in results:
            if r.error:
                failed += 1
                self.log.appendPlainText(f"{r.source.name}: FAILED: {r.error}")
            elif r.skipped:
                self.log.appendPlainText(f"{r.source.name}: skipped ({r.skipped})")
            else:
                cuts = ", ".join(f"{t:.2f}s" for t in r.cuts) or "none"
                line = f"{r.source.name}: {len(r.cuts) + 1} scenes (cuts: {cuts})"
                if not self._dry:
                    line += f", {len(r.clips)} clips written"
                self.log.appendPlainText(line)
                clips += [str(p) for p in r.clips]
        if not results:
            self.status.setText("No videos found." + ("" if self.recursive.isChecked()
                                                      else " Tick 'Include sub-folders' to look deeper."))
            return
        verb = "Previewed" if self._dry else "Split"
        self.status.setText(f"{verb} {len(results) - failed} of {len(results)} videos"
                            + (f", {len(clips)} clips in {Path(self.dst.text())}" if not self._dry else "."))
        if clips and self.on_clips and self.add_to_project.isChecked():
            self.on_clips(clips)

    def _on_failed(self, msg: str) -> None:
        self._busy(False)
        self.status.setText(msg)
        if msg != "Cancelled.":
            QMessageBox.critical(self, "Split failed", msg)

    def reject(self) -> None:
        if self._worker and self._thread and self._thread.isRunning():
            self.stop()
            self.wait()
        super().reject()

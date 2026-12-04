"""PySide6 front end. It only edits a `Project` and hands it to the same Renderer the CLI uses."""

from __future__ import annotations

import copy
import logging
import random
import re
import sys
import threading
from pathlib import Path

try:
    from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
    from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
                                   QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                                   QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
                                   QProgressBar, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)
except ImportError as exc:  # pragma: no cover
    raise SystemExit("The GUI needs PySide6. Re-run the install script, or: uv sync --extra gui") from exc

from ezmvm.storage import load_project, project_to_dict, save_project
from ezmvm.choreography import (VARIETY_LABELS, VARIETY_TOGGLES, AudioSettings, Clip, CreditsSettings, IntroSettings, OverlaySpec, Project,
                          credits_background_image)
from ezmvm.credits import plan_credits
from ezmvm.media import Cancelled
from ezmvm.plugins import default_registry
from ezmvm.scenes import VIDEO_EXTS


VIDEO_FILTER = "Video (*.mp4 *.mkv *.mov *.webm *.avi *.m4v);;All files (*)"
AUDIO_FILTER = "Audio (*.mp3 *.wav *.flac *.ogg *.m4a *.aac *.opus);;All files (*)"
IMAGE_FILTER = "Images (*.png *.webp *.jpg *.jpeg);;All files (*)"
PROJECT_FILTER = "EZ-MVM project (*.toml)"
RESOLUTIONS = {"1080p (1920x1080)": (1920, 1080), "720p (1280x720)": (1280, 720),
               "4K (3840x2160)": (3840, 2160), "Vertical 1080x1920": (1080, 1920),
               "Square 1080x1080": (1080, 1080)}
POSITIONS = ["bottom-right", "bottom-left", "top-right", "top-left", "center"]
DROP_STYLE = "border: 2px dashed palette(highlight);"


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


def _local_paths(mime) -> list[str]:
    return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()] if mime.hasUrls() else []


class DropLineEdit(QLineEdit):
    """A line edit that takes one dropped file with a wanted extension (instead of pasting its file:// URL)."""

    def __init__(self, exts: set[str]) -> None:
        super().__init__()
        self.exts = exts

    def _wanted(self, event) -> str | None:
        files, _ = collect_media(_local_paths(event.mimeData())[:1], self.exts)
        return files[0] if files else None

    def dragEnterEvent(self, event) -> None:
        if self._wanted(event):
            event.acceptProposedAction()
            self.setStyleSheet(DROP_STYLE)
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self._wanted(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self.setStyleSheet("")

    def dropEvent(self, event) -> None:
        self.setStyleSheet("")
        path = self._wanted(event)
        if path:
            self.setText(path)
            event.acceptProposedAction()


class ClipList(QListWidget):
    """The clip list: drag to reorder, or drop video files and folders from the desktop to import them."""

    def __init__(self, on_drop) -> None:
        super().__init__()
        self.on_drop = on_drop  # on_drop(paths, row): row is where they were dropped, or None for the end
        self.setDragDropMode(QAbstractItemView.InternalMove)  # external file drops are handled below
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)

    def _drop_row(self, pos) -> int | None:
        item = self.itemAt(pos)
        if item is None:
            return None
        row = self.row(item)
        return row + 1 if pos.y() > self.visualItemRect(item).center().y() else row

    def dragEnterEvent(self, event) -> None:
        if _local_paths(event.mimeData()):
            event.acceptProposedAction()
            self.setStyleSheet(DROP_STYLE)
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if _local_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:
        self.setStyleSheet("")
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self.setStyleSheet("")
        paths = _local_paths(event.mimeData())
        if not paths:
            super().dropEvent(event)
            return
        event.setDropAction(Qt.CopyAction)
        event.accept()
        self.on_drop(paths, self._drop_row(event.position().toPoint()))


class FilePicker(QWidget):
    def __init__(self, caption: str, file_filter: str, save: bool = False) -> None:
        super().__init__()
        self.caption, self.file_filter, self.save = caption, file_filter, save
        self.edit = QLineEdit() if save else DropLineEdit(filter_exts(file_filter))
        btn = QPushButton("Browse…")
        btn.clicked.connect(self._browse)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(btn)

    def _browse(self) -> None:
        dlg = QFileDialog.getSaveFileName if self.save else QFileDialog.getOpenFileName
        path, _ = dlg(self, self.caption, self.edit.text(), self.file_filter)
        if path:
            self.edit.setText(path)

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, value: str) -> None:
        self.edit.setText(value)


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


class LogHandler(logging.Handler, QObject):
    message = Signal(str)

    def __init__(self) -> None:
        logging.Handler.__init__(self)
        QObject.__init__(self)

    def emit(self, record: logging.LogRecord) -> None:
        self.message.emit(self.format(record))


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.resize(1180, 760)
        self.registry = default_registry()
        self.project_path: Path | None = None
        self._saved_state: dict | None = None
        self.base_dir = Path.cwd()
        self._thread: QThread | None = None
        self._worker: RenderWorker | None = None

        from ezmvm.gui.timeline_editor import TimelineEditor

        self.timeline = TimelineEditor(self.registry, base=lambda: self._loaded, current=self.project_from_widgets,
                                       add_clips=self.add_clip_paths, remove_clips=self.remove_clip_paths,
                                       mark_beats=self.mark_beats_for)
        tabs = QTabWidget()
        self.tabs = tabs
        tabs.addTab(self._build_media_tab(), "Music && clips")
        tabs.addTab(self.timeline, "Timeline")
        tabs.addTab(self._build_edit_tab(), "Beats && transitions")
        tabs.addTab(self._build_extras_tab(), "Intro, watermark, credits")
        tabs.addTab(self._build_output_tab(), "Output")

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.status = QLabel("Ready.")
        self.log_view = QPlainTextEdit(readOnly=True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setFixedHeight(110)

        open_btn, save_btn = QPushButton("Open project…"), QPushButton("Save project")
        save_as_btn = QPushButton("Save as…")
        open_btn.clicked.connect(lambda: self.open_project())
        save_btn.clicked.connect(self.save_project)
        save_as_btn.clicked.connect(self.save_project_as)
        for keys, slot in ((QKeySequence.Open, lambda: self.open_project()), (QKeySequence.Save, self.save_project),
                           (QKeySequence("Ctrl+Shift+S"), self.save_project_as)):  # Windows has no SaveAs default
            act = QAction(self, shortcut=keys)
            act.triggered.connect(slot)
            self.addAction(act)
        self.analyse_btn = QPushButton("Detect beats")
        self.analyse_btn.clicked.connect(self.analyse)
        self.animatic_btn = QPushButton("Preview animatic")
        self.animatic_btn.setToolTip("Quick low-res render: color fields instead of footage, with beats, "
                                     "sections and transitions marked. Needs only the song.")
        self.animatic_btn.clicked.connect(lambda: self.start_render(animatic=True))
        self.render_btn = QPushButton("Render video")
        self.render_btn.setDefault(True)
        self.render_btn.clicked.connect(lambda: self.start_render())
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_render)

        buttons = QHBoxLayout()
        for b in (open_btn, save_btn, save_as_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        for b in (self.analyse_btn, self.animatic_btn, self.render_btn, self.cancel_btn):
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

    # ------------------------------------------------------------------ tabs
    def _build_media_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout()
        self.audio_pick = FilePicker("Choose song", AUDIO_FILTER)
        self.audio_start = self._seconds()
        self.audio_end = self._seconds(special="to the end")
        form.addRow("Song", self.audio_pick)
        form.addRow("Start at", self.audio_start)
        form.addRow("End at", self.audio_end)

        self.clip_list = ClipList(self.drop_clip_paths)
        add, rm = QPushButton("Add clips…"), QPushButton("Remove")
        split = QPushButton("Split videos into scenes…")
        split.setToolTip("Pre-process a folder of long videos: save every scene (between the cuts already in "
                         "them) as its own clip, in another folder.")
        split.clicked.connect(self.open_scene_split)
        add.clicked.connect(self._add_clips)
        rm.clicked.connect(lambda: [self.clip_list.takeItem(self.clip_list.row(i))
                                    for i in self.clip_list.selectedItems()])
        beats = QPushButton("Mark beats / split…")
        beats.setToolTip("Mark a clip's visual beats (a step, a punch, a slam): the moments that should land "
                         "on the music's beat. The render shifts the clip, and its speed by up to 10%, to line "
                         "them up. You can also cut a clip in two there, at a scene cut the splitter missed.")
        beats.clicked.connect(lambda: self.open_clip_beats())
        self.clip_list.itemDoubleClicked.connect(lambda it: self.open_clip_beats(self.clip_list.row(it)))
        self.sync_box = QCheckBox("Line up marked beats with the music")
        self.sync_box.setToolTip("Move each clip's in-point (and nudge its speed) so its marked beats land on "
                                 "the music's beats")
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(rm)
        row.addWidget(beats)
        row.addWidget(split)
        row.addWidget(self.sync_box)
        row.addStretch(1)
        row.addWidget(QLabel("Drop videos or folders here. Drag to reorder. Double-click to mark beats."))

        lay = QVBoxLayout(w)
        lay.addLayout(form)
        lay.addWidget(QLabel("Video clips"))
        lay.addWidget(self.clip_list, 1)
        lay.addLayout(row)
        return w

    def _build_edit_tab(self) -> QWidget:
        w = QWidget()
        beats = QGroupBox("Beat sync")
        f = QFormLayout(beats)
        self.detector = QComboBox()
        for name, desc in self.registry.describe("beat_detectors"):
            self.detector.addItem(name, name)
            self.detector.setItemData(self.detector.count() - 1, desc, Qt.ToolTipRole)
        self.every = QSpinBox(minimum=1, maximum=64)
        from ezmvm.grid import TIME_SIGNATURES
        self.time_sig = QComboBox(editable=True)
        self.time_sig.addItems(TIME_SIGNATURES)
        self.time_sig.setToolTip("Beats per bar, so the app knows which beats are downbeats (bars count from "
                                 "each section's first beat). 6/8, 9/8 and 12/8 count dotted-quarter beats: "
                                 "6/8 is two beats a bar, each split in three. Sections can set their own.")
        self.min_shot = QDoubleSpinBox(minimum=0.1, maximum=30, singleStep=0.25, suffix=" s")
        self.bpm_label = QLabel("Not analysed yet.")
        f.addRow("Detector", self.detector)
        f.addRow("Cut every", self.every)
        f.addRow("Time signature", self.time_sig)
        f.addRow("Shortest shot", self.min_shot)
        f.addRow("Tempo", self.bpm_label)

        trans = QGroupBox("Transitions (tick the ones to use)")
        t = QVBoxLayout(trans)
        self.trans_list = QListWidget()
        for name, desc in self.registry.describe("transitions"):
            item = QListWidgetItem(f"{name}  ·  {desc}")
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.trans_list.addItem(item)
        tf = QFormLayout()
        self.trans_mode = QComboBox()
        self.trans_mode.addItems(["cycle", "random"])
        self.trans_dur = QDoubleSpinBox(minimum=0.05, maximum=5, singleStep=0.05, suffix=" s")
        self.sequencer = QComboBox()
        for name, desc in self.registry.describe("sequencers"):
            self.sequencer.addItem(f"{name}: {desc}", name)
        tf.addRow("Order", self.trans_mode)
        tf.addRow("Length", self.trans_dur)
        tf.addRow("Clip order", self.sequencer)
        self.sequencer.setToolTip("Used when Varied clips (below) is off.")
        # The seed fixes which footage auto-fill picks; Reshuffle rolls a new one. Placed clips never change.
        self.seq_seed = QSpinBox(minimum=0, maximum=999999, objectName="seq_seed",
                                 toolTip="Same seed, same auto-filled footage. Clips you placed never change.")
        self.seq_seed.setKeyboardTracking(False)
        reshuffle = QPushButton("Reshuffle", objectName="reshuffle",
                                toolTip="Pick different footage for every auto-filled shot.")
        reshuffle.clicked.connect(self._reshuffle)
        seed_row = QHBoxLayout()
        seed_row.addWidget(self.seq_seed, 1)
        seed_row.addWidget(reshuffle)
        tf.addRow("Shuffle seed", seed_row)
        t.addWidget(self.trans_list, 1)
        t.addLayout(tf)

        variety = QGroupBox("Auto-fill variety (placed clips and pinned shots never change)")
        vf = QVBoxLayout(variety)
        grid = QGridLayout()
        self.variety_boxes: dict[str, QCheckBox] = {}
        for n, (name, text, tip) in enumerate(VARIETY_LABELS):
            box = QCheckBox(text, objectName=f"variety_{name}", toolTip=tip)
            box.toggled.connect(self._variety_toggled)
            self.variety_boxes[name] = box
            grid.addWidget(box, n // 3, n % 3)
        vf.addLayout(grid)
        self.swing_amount = QDoubleSpinBox(minimum=0.5, maximum=0.75, singleStep=0.01, decimals=2,
                                           toolTip="Where a swung off-beat cut lands in its beat: 0.50 is straight, "
                                                   "0.67 is a triplet feel.")
        sw = QHBoxLayout()
        sw.addWidget(QLabel("Swing amount"))
        sw.addWidget(self.swing_amount)
        sw.addStretch(1)
        vf.addLayout(sw)
        self.wild_box = QCheckBox("Wild Card: all of the above except Swing, whatever they're set to", objectName="variety_wild",
                                  toolTip="Turns on every kind of variety except Swing (the song's feel) without changing the toggles above, "
                                          "so turning it off brings back your own settings. Sections can override.")
        self.wild_box.toggled.connect(self._variety_toggled)
        vf.addWidget(self.wild_box)
        pat_btn = QPushButton("Patterns…", objectName="patterns_btn",
                              toolTip="Edit the patterns Varied layouts uses, save your own, and pick which this "
                                      "project may use.")
        pat_btn.clicked.connect(self.edit_patterns)
        prow = QHBoxLayout()
        prow.addWidget(pat_btn)
        prow.addStretch(1)
        vf.addLayout(prow)

        lay = QVBoxLayout(w)
        lay.addWidget(beats)
        lay.addWidget(trans, 1)
        lay.addWidget(variety)
        return w

    def edit_patterns(self, *_, dialog=None) -> bool:
        from ezmvm.gui.pattern_editor import PatternsDialog

        dlg = dialog or PatternsDialog(self._loaded, self.registry, self)
        if dialog is None and dlg.exec() != PatternsDialog.Accepted:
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

    def _variety_toggled(self, *_):
        """Wild Card greys out the individual toggles (they keep their values); varied clips the clip order."""
        wild = self.wild_box.isChecked()
        for name, box in self.variety_boxes.items():
            box.setEnabled(not wild or name not in VARIETY_TOGGLES)  # swing stays the user's call
        self.sequencer.setEnabled(not (wild or self.variety_boxes["clips"].isChecked()))

    def _build_extras_tab(self) -> QWidget:
        w = QWidget()
        self.intro_box = QGroupBox("Intro clip (played before every video)", checkable=True)
        f = QFormLayout(self.intro_box)
        self.intro_pick = FilePicker("Choose intro clip", VIDEO_FILTER)
        f.addRow("Clip", self.intro_pick)

        self.wm_box = QGroupBox("Watermark", checkable=True)
        f = QFormLayout(self.wm_box)
        self.wm_pick = FilePicker("Choose watermark image", IMAGE_FILTER)
        self.wm_pos = QComboBox()
        self.wm_pos.addItems(POSITIONS)
        self.wm_opacity = QDoubleSpinBox(minimum=0.05, maximum=1, singleStep=0.05)
        self.wm_scale = QDoubleSpinBox(minimum=0.02, maximum=1, singleStep=0.01)
        f.addRow("Image", self.wm_pick)
        f.addRow("Position", self.wm_pos)
        f.addRow("Opacity", self.wm_opacity)
        f.addRow("Width (fraction of video)", self.wm_scale)

        self.credits_box = QGroupBox("Credits", checkable=True)
        f = QFormLayout(self.credits_box)
        self.credits_text = QPlainTextEdit(placeholderText="One credit per line, e.g.\nSong: Artist - Title")
        self.credits_scroll = QCheckBox("Scroll up the screen")
        self.credits_place = QComboBox()
        self.credits_place.addItem("After the video", "append")
        self.credits_place.addItem("Over the video's ending", "overlap")
        self.credits_dur = QDoubleSpinBox(minimum=0, maximum=600, suffix=" s", specialValueText="Auto")
        self.credits_dur.setToolTip("Auto: scroll at a comfortable reading speed (or 6 s for a static card).")
        self.credits_size = QSpinBox(minimum=8, maximum=300)
        self.credits_dim = QSpinBox(minimum=0, maximum=100, suffix=" %")
        self.credits_dim.setToolTip("How much to darken the footage behind the credits so they stay readable.")
        self.credits_bg = FilePicker("Choose credits background image", IMAGE_FILTER)
        self.credits_bg.edit.setPlaceholderText("Optional: an image behind the credits (default: solid color)")
        self.credits_hint = QLabel(wordWrap=True)
        f.addRow("Lines", self.credits_text)
        f.addRow("", self.credits_scroll)
        f.addRow("Place", self.credits_place)
        f.addRow("Duration", self.credits_dur)
        f.addRow("Font size", self.credits_size)
        f.addRow("Darken footage", self.credits_dim)
        f.addRow("Background", self.credits_bg)
        f.addRow("", self.credits_hint)
        for sig in (self.credits_text.textChanged, self.credits_scroll.toggled, self.credits_place.currentIndexChanged,
                    self.credits_dur.valueChanged, self.credits_size.valueChanged):
            sig.connect(self._update_credits_hint)

        lay = QVBoxLayout(w)
        for box in (self.intro_box, self.wm_box, self.credits_box):
            lay.addWidget(box)
        lay.addStretch(1)
        return w

    def _build_output_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.out_pick = FilePicker("Save video as", "MP4 video (*.mp4)", save=True)
        self.resolution = QComboBox()
        self.resolution.addItems(RESOLUTIONS)
        self.resolution.currentTextChanged.connect(self._update_credits_hint)
        self.fps = QComboBox()
        self.fps.addItems(["24", "25", "30", "50", "60"])
        self.fit = QComboBox()
        self.fit.addItem("Crop to fill the frame", "crop")
        self.fit.addItem("Letterbox (keep whole image)", "pad")
        self.crf = QSpinBox(minimum=0, maximum=51, toolTip="Lower is better quality and bigger files.")
        self.fade_out = self._seconds()
        self.duck = QSpinBox(minimum=0, maximum=100, suffix=" %", singleStep=5)
        self.duck.setToolTip("How loud the music stays while a shot plays its clip's own sound "
                             "(turned on per slot in the Timeline tab). 100 % leaves the music alone.")
        f.addRow("Save to", self.out_pick)
        f.addRow("Resolution", self.resolution)
        f.addRow("Frame rate", self.fps)
        f.addRow("Framing", self.fit)
        f.addRow("Quality (CRF)", self.crf)
        f.addRow("Music fade-out", self.fade_out)
        f.addRow("Music under clip sound", self.duck)
        return w

    @staticmethod
    def _seconds(special: str | None = None) -> QDoubleSpinBox:
        s = QDoubleSpinBox(minimum=0, maximum=24 * 3600, decimals=2, singleStep=1, suffix=" s")
        if special:
            s.setSpecialValueText(special)
        return s

    @staticmethod
    def _clip_item(clip: Clip) -> QListWidgetItem:
        item = QListWidgetItem()
        MainWindow._set_clip(item, clip)
        return item

    @staticmethod
    def _set_clip(item: QListWidgetItem, clip: Clip) -> None:
        n = len(clip.beats)
        item.setText(clip.path + (f"    ♪ {n} beat{'s' if n != 1 else ''}" if n else ""))
        item.setData(Qt.UserRole, clip)  # keeps start/end trims and beats that the list doesn't show

    def add_clip_paths(self, paths: list[str], row: int | None = None) -> None:
        for i, p in enumerate(paths):
            if row is None:
                self.clip_list.addItem(self._clip_item(Clip(path=p)))
            else:
                self.clip_list.insertItem(row + i, self._clip_item(Clip(path=p)))

    def drop_clip_paths(self, paths: list[str], row: int | None = None) -> None:
        """Import video files and folders dropped on the clip list, skipping non-videos and clips already in it."""
        videos, skipped = collect_media(paths, VIDEO_EXTS)
        base = Project(base_dir=self.base_dir)
        have = {str(base.resolve(self.clip_at(i).path).resolve()) for i in range(self.clip_list.count())}
        new, dupes = [], 0
        for v in videos:
            key = str(Path(v).resolve())
            if key in have:
                dupes += 1
            else:
                have.add(key)
                new.append(v)
        self.add_clip_paths(new, row)
        msg = f"Added {len(new)} clip{'s' if len(new) != 1 else ''}."
        if dupes:
            msg += f" {dupes} already in the list."
        if skipped:
            names = ", ".join(Path(p).name for p in skipped[:3]) + ("…" if len(skipped) > 3 else "")
            msg += f" Skipped {len(skipped)} non-video file{'s' if len(skipped) != 1 else ''}: {names}"
        if not new and not dupes and not skipped:
            msg = "No video files found in what was dropped."
        self.status.setText(msg)

    def clip_at(self, row: int) -> Clip:
        return self.clip_list.item(row).data(Qt.UserRole)

    def open_clip_beats(self, row: int | None = None):
        """Open the beat-marking dialog on a clip (default: the selected one), with every clip one click away."""
        if not self.clip_list.count():
            QMessageBox.information(self, "No clips", "Add some clips first.")
            return None
        if row is None:
            row = self.clip_list.currentRow() if self.clip_list.currentRow() >= 0 else 0
        from ezmvm.gui.clip_beats import ClipBeatsDialog
        clips = [self.clip_at(i) for i in range(self.clip_list.count())]
        base = Project(base_dir=self.base_dir)
        dlg = ClipBeatsDialog(self, clips, row, resolve=base.resolve, on_split=self._clip_split)

        def accepted():
            for i, clip in enumerate(dlg.clips()):
                if i < self.clip_list.count():
                    self._set_clip(self.clip_list.item(i), clip)
            if self.tabs.currentWidget() is self.timeline:
                self.timeline.refresh()
        dlg.accepted.connect(accepted)
        dlg.open()
        return dlg

    def _clip_split(self, row: int, parts: list[Clip]) -> None:
        """A clip was cut in two in the beats dialog: its parts take its place in the list."""
        self.clip_list.takeItem(row)
        for k, clip in enumerate(parts):
            self.clip_list.insertItem(row + k, self._clip_item(clip))
        if self.tabs.currentWidget() is self.timeline:
            self.timeline.refresh()

    def mark_beats_for(self, path: str):
        """Open the dialog on the clip with this (absolute) path, e.g. from the timeline's clip bin."""
        base = Project(base_dir=self.base_dir)
        for i in range(self.clip_list.count()):
            if str(base.resolve(self.clip_at(i).path)) == str(Path(path).resolve()):
                return self.open_clip_beats(i)
        return None

    def remove_clip_paths(self, paths: list[str]) -> None:
        targets = {str(Path(p).resolve()) for p in paths}
        for i in reversed(range(self.clip_list.count())):
            clip = self.clip_at(i)
            if str(self._loaded.resolve(clip.path)) in targets:
                self.clip_list.takeItem(i)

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
        self.audio_pick.setText(p.audio.path)
        self.audio_start.setValue(p.audio.start)
        self.audio_end.setValue(p.audio.end or 0)
        self.clip_list.clear()
        for c in p.clips:
            self.clip_list.addItem(self._clip_item(c))
        self.sync_box.setChecked(p.clip_sync.enabled)

        self._select(self.detector, p.beats.detector)
        self.every.setValue(p.beats.every)
        self.time_sig.setCurrentText(p.beats.time_signature)
        self.min_shot.setValue(p.beats.min_shot)
        pool = set(p.transitions.pool)
        for i in range(self.trans_list.count()):
            item = self.trans_list.item(i)
            item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in pool else Qt.Unchecked)
        self.trans_mode.setCurrentText(p.transitions.mode)
        self.trans_dur.setValue(p.transitions.duration)
        self._select(self.sequencer, p.sequencer.name)
        self.seq_seed.setValue(p.sequencer.seed or 0)
        for name, box in self.variety_boxes.items():
            box.setChecked(getattr(p.variety, name))
        self.swing_amount.setValue(p.variety.swing_amount)
        self.wild_box.setChecked(p.variety.wild)
        self._variety_toggled()

        self.intro_box.setChecked(p.intro is not None)
        self.intro_pick.setText(p.intro.path if p.intro else "")
        wm = next((o for o in p.overlays if o.type == "watermark"), None)
        self.wm_box.setChecked(wm is not None)
        wo = wm.options if wm else {}
        self.wm_pick.setText(wo.get("path", ""))
        self.wm_pos.setCurrentText(wo.get("position", "bottom-right"))
        self.wm_opacity.setValue(float(wo.get("opacity", 0.6)))
        self.wm_scale.setValue(float(wo.get("scale", 0.12)))
        c = p.credits or CreditsSettings()
        self.credits_box.setChecked(p.credits is not None)
        self.credits_text.setPlainText("\n".join(c.lines))
        self.credits_scroll.setChecked(c.scroll)
        self._select(self.credits_place, c.placement)
        self.credits_dur.setValue(c.duration)
        self.credits_size.setValue(c.fontsize)
        self.credits_dim.setValue(round(c.dim * 100))
        self.credits_bg.setText(c.background if credits_background_image(Project(credits=c)) else "")
        self._credits_extra = c

        o = p.output
        self.out_pick.setText(o.path)
        res = next((k for k, v in RESOLUTIONS.items() if v == (o.width, o.height)), None)
        if res is None:
            res = f"Custom ({o.width}x{o.height})"
            RESOLUTIONS[res] = (o.width, o.height)
            self.resolution.addItem(res)
        self.resolution.setCurrentText(res)
        self.fps.setCurrentText(str(o.fps))
        self._select(self.fit, o.fit)
        self.crf.setValue(o.crf)
        self.fade_out.setValue(p.audio.fade_out)
        self.duck.setValue(round(p.audio.duck * 100))
        self._loaded = p
        self._update_credits_hint()
        if hasattr(self, "timeline"):
            self.timeline.history = type(self.timeline.history)()
            self.timeline.analysis = None
            self.timeline.inspector.clear()
            self.timeline.canvas.selected_shot = self.timeline.canvas.selected_section = None
            if self.tabs.currentWidget() is self.timeline:
                self.timeline.reload()

    def project_from_widgets(self) -> Project:
        base = self._loaded
        p = copy.deepcopy(base)  # keeps settings the GUI doesn't expose (seeds, plugin options, ...)
        p.base_dir, p.intro, p.credits = self.base_dir, None, None
        p.audio = AudioSettings(path=self.audio_pick.text(), start=self.audio_start.value(),
                                end=self.audio_end.value() or None, fade_out=self.fade_out.value(),
                                duck=self.duck.value() / 100)
        p.clips = [copy.deepcopy(self.clip_at(i)) for i in range(self.clip_list.count())]
        p.clip_sync.enabled = self.sync_box.isChecked()
        p.beats.detector = self.detector.currentData()
        p.beats.every = self.every.value()
        p.beats.time_signature = self.time_sig.currentText().strip() or "4/4"
        p.beats.min_shot = self.min_shot.value()
        checked = [self.trans_list.item(i).data(Qt.UserRole) for i in range(self.trans_list.count())
                   if self.trans_list.item(i).checkState() == Qt.Checked]
        # Keep the project's order (it matters in "cycle" mode); newly ticked ones go at the end.
        pool = [n for n in base.transitions.pool if n in checked]
        p.transitions.pool = pool + [n for n in checked if n not in pool] or ["cut"]
        p.transitions.mode = self.trans_mode.currentText()
        p.transitions.duration = self.trans_dur.value()
        p.sequencer.name = self.sequencer.currentData()
        p.sequencer.seed = self.seq_seed.value()
        for name, box in self.variety_boxes.items():
            setattr(p.variety, name, box.isChecked())
        p.variety.swing_amount = round(self.swing_amount.value(), 2)
        p.variety.wild = self.wild_box.isChecked()
        if self.intro_box.isChecked() and self.intro_pick.text():
            p.intro = IntroSettings(self.intro_pick.text())
        # Keep any non-watermark overlays from the project file (e.g. from third-party plugins).
        p.overlays = [o for o in base.overlays if o.type != "watermark"]
        if self.wm_box.isChecked() and self.wm_pick.text():
            wm = next((o for o in base.overlays if o.type == "watermark"), OverlaySpec("watermark"))
            p.overlays.insert(0, OverlaySpec("watermark", {**wm.options, "path": self.wm_pick.text(),
                                                           "position": self.wm_pos.currentText(),
                                                           "opacity": round(self.wm_opacity.value(), 2),
                                                           "scale": round(self.wm_scale.value(), 3)}))
        if self.credits_box.isChecked():
            c = self._credits_extra
            bg = self.credits_bg.text()
            if not bg and credits_background_image(Project(credits=c)):
                bg = "black"  # image removed: back to a plain color
            p.credits = CreditsSettings(
                lines=[ln for ln in self.credits_text.toPlainText().splitlines()],
                duration=self.credits_dur.value(), fontsize=self.credits_size.value(),
                font=c.font, color=c.color, background=bg or c.background,
                scroll=self.credits_scroll.isChecked(), placement=self.credits_place.currentData(),
                dim=self.credits_dim.value() / 100)
        w, h = RESOLUTIONS[self.resolution.currentText()]
        p.output.path, p.output.width, p.output.height = self.out_pick.text() or "output.mp4", w, h
        p.output.fps = int(self.fps.currentText())
        p.output.fit = self.fit.currentData()
        p.output.crf = self.crf.value()
        return p

    def _update_credits_hint(self) -> None:
        """Say how long the credits run and whether they'll be readable; grey out what doesn't apply."""
        overlap = self.credits_place.currentData() == "overlap"
        self.credits_dim.setEnabled(overlap)
        self.credits_bg.setEnabled(not overlap)
        c = CreditsSettings(lines=self.credits_text.toPlainText().splitlines(), duration=self.credits_dur.value(),
                            fontsize=self.credits_size.value(), scroll=self.credits_scroll.isChecked())
        h = RESOLUTIONS.get(self.resolution.currentText(), (0, 1080))[1] if hasattr(self, "resolution") else 1080
        plan = plan_credits(c, h, h, float("inf"))
        where = "over the last" if overlap else "after the video, adding"
        text = f"Runs {where} {plan.duration:.0f} s."
        if plan.speed:
            text += f" Each line is on screen for about {plan.read_seconds:.1f} s."
            if plan.too_fast:
                text += " That's too fast to read: use a longer duration, or Auto."
        elif plan.block > h:
            text += " The list is taller than the screen: turn on scrolling."
        self.credits_hint.setText(text)

    def _reshuffle(self) -> None:
        old = self.seq_seed.value()
        new = old
        while new == old:
            new = random.randint(1, self.seq_seed.maximum())
        self.seq_seed.setValue(new)

    @staticmethod
    def _select(combo: QComboBox, value: str) -> None:
        idx = combo.findData(value)
        if idx < 0:
            idx = combo.findText(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    # ------------------------------------------------------------------ actions
    def open_project(self, path: str | None = None) -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open project", str(self.base_dir), PROJECT_FILTER)
        if not path:
            return
        try:
            self.load_into_widgets(load_project(path))
        except Exception as exc:
            QMessageBox.critical(self, "Could not open project", str(exc))
            return
        self.project_path = Path(path)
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
            tl = getattr(self.timeline, "tl", None) if hasattr(self, "timeline") else None
            if tl is not None and self._loaded is not None:
                from ezmvm.patterns import embed_used
                embed_used(self._loaded, tl)  # library patterns it uses travel with the project
            save_project(self.project_from_widgets(), path)
        except Exception as exc:
            QMessageBox.critical(self, "Could not save project", str(exc))
            return False
        self.project_path = path
        self._mark_clean()
        self.status.setText(f"Saved {path}")
        return True

    def _current_state(self) -> dict | None:
        try:
            return project_to_dict(self.project_from_widgets())
        except Exception:  # a half-edited widget shouldn't break the title bar
            return None

    def _mark_clean(self) -> None:
        self._saved_state = self._current_state()
        name = self.project_path.name if self.project_path else "Untitled"
        self.setWindowTitle(f"{name}[*] - EZ Music Video Maker")
        self.setWindowModified(False)

    def _check_modified(self) -> None:
        state = self._current_state()
        if state is not None:
            self.setWindowModified(state != self._saved_state)

    def analyse(self) -> None:
        from ezmvm.render import detect_beats
        p = self.project_from_widgets()
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            beats, duration = detect_beats(p, self.registry)
        except Exception as exc:
            QMessageBox.warning(self, "Beat detection failed", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        if len(beats) > 1:
            import numpy as np
            bpm = 60 / float(np.median(np.diff(beats)))
            cuts = max(1, len(beats) // p.beats.every)
            self.bpm_label.setText(f"~{bpm:.1f} BPM, {len(beats)} beats, about {cuts} cuts")
        else:
            self.bpm_label.setText("No clear beat found. Try the 'fixed' detector.")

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

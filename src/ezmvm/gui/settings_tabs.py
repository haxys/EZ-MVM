"""The main window's settings tabs. Each shows part of a Project: `load(project)` fills the widgets and
`store(project, base)` writes them into `project` (a copy of `base`, the project as loaded, which keeps
settings the tab doesn't show)."""

from __future__ import annotations

import copy
import random

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from ezmvm.app import VARIETY_LABELS
from ezmvm.choreography import (INTRO_BACKGROUND, INTRO_FADE, INTRO_SCALE, VARIETY_TOGGLES, CreditsSettings,
                                IntroSettings, OverlaySpec, Project, credits_background_image)
from ezmvm.credits import plan_credits
from ezmvm.grid import TIME_SIGNATURES
from ezmvm.gui.widgets import AUDIO_FILTER, IMAGE_FILTER, INTRO_FILTER, ClipList, Columns, FilePicker, field, flow
from ezmvm.plugins import Registry

RESOLUTIONS = {"1080p (1920x1080)": (1920, 1080), "720p (1280x720)": (1280, 720),
               "4K (3840x2160)": (3840, 2160), "Vertical 1080x1920": (1080, 1920),
               "Square 1080x1080": (1080, 1080)}
POSITIONS = {"bottom-right": "Bottom right corner", "bottom-left": "Bottom left corner",
             "top-right": "Top right corner", "top-left": "Top left corner", "center": "Center"}


def seconds_box(special: str | None = None, step: float = 1.0) -> QDoubleSpinBox:
    s = QDoubleSpinBox(minimum=0, maximum=24 * 3600, decimals=2, singleStep=step, suffix=" s")
    if special:
        s.setSpecialValueText(special)
    return s


def select_data(combo: QComboBox, value: str) -> None:
    """Select the item whose data (or else text) is `value`; leave the combo alone if there is none."""
    idx = combo.findData(value)
    if idx < 0:
        idx = combo.findText(value)
    if idx >= 0:
        combo.setCurrentIndex(idx)


class MediaTab(QWidget):
    """Music & clips: the song and its trim, the clip list, clip sync. The window handles the clip actions."""

    def __init__(self, on_drop, on_add, on_beats, on_split) -> None:
        super().__init__()
        form = QFormLayout()
        self.audio_pick = FilePicker("Choose song", AUDIO_FILTER)
        self.audio_start = seconds_box(step=0.1)  # a whole second is a big jump in a 3-minute song
        self.audio_end = seconds_box(special="to the end", step=0.1)
        form.addRow("Song", self.audio_pick)
        form.addRow(flow(field("Start at", self.audio_start), field("End at", self.audio_end)))

        self.clip_list = ClipList(on_drop)
        add, rm = QPushButton("Add clips…"), QPushButton("Remove")
        split = QPushButton("Split videos into scenes…")
        split.setToolTip("Pre-process a folder of long videos: save every scene (between the cuts already in "
                         "them) as its own clip, in another folder.")
        split.clicked.connect(lambda: on_split())
        add.clicked.connect(lambda: on_add())
        rm.clicked.connect(lambda: [self.clip_list.takeItem(self.clip_list.row(i))
                                    for i in self.clip_list.selectedItems()])
        beats = QPushButton("Mark beats / split…")
        beats.setToolTip("Mark a clip's visual beats (a step, a punch, a slam): the moments that should land "
                         "on the music's beat. The render shifts the clip, and its speed by up to 10%, to line "
                         "them up. You can also cut a clip in two there, at a scene cut the splitter missed.")
        beats.clicked.connect(lambda: on_beats(None))
        self.clip_list.itemDoubleClicked.connect(lambda it: on_beats(self.clip_list.row(it)))
        self.sync_box = QCheckBox("Line up marked beats with the music")
        self.sync_box.setToolTip("Move each clip's in-point (and nudge its speed) so its marked beats land on "
                                 "the music's beats")
        row = flow(add, rm, beats, split, self.sync_box,
                   QLabel("Drop videos or folders here. Drag to reorder. Double-click to mark beats."))

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(QLabel("Video clips"))
        lay.addWidget(self.clip_list, 1)
        lay.addLayout(row)

    def load(self, p: Project) -> None:
        self.audio_pick.setText(p.audio.path)
        self.audio_start.setValue(p.audio.start)
        self.audio_end.setValue(p.audio.end or 0)
        self.clip_list.set_clips(p.clips)
        self.sync_box.setChecked(p.clip_sync.enabled)

    def store(self, p: Project, base: Project) -> None:
        p.audio.path, p.audio.start = self.audio_pick.text(), self.audio_start.value()
        p.audio.end = self.audio_end.value() or None
        p.clips = [copy.deepcopy(c) for c in self.clip_list.clips()]
        p.clip_sync.enabled = self.sync_box.isChecked()


class EditTab(QWidget):
    """Beats & transitions: beat detection, transitions, clip order and auto-fill variety."""

    def __init__(self, registry: Registry, on_patterns) -> None:
        super().__init__()
        self.registry = registry
        beats = QGroupBox("Beat sync")
        f = QVBoxLayout(beats)
        self.detector = QComboBox()
        for name, desc in self.registry.describe("beat_detectors"):
            self.detector.addItem(name, name)
            self.detector.setItemData(self.detector.count() - 1, desc, Qt.ItemDataRole.ToolTipRole)
        self.every = QSpinBox(minimum=1, maximum=64)
        self.time_sig = QComboBox(editable=True)
        self.time_sig.addItems(TIME_SIGNATURES)
        self.time_sig.setToolTip("Beats per bar, so the app knows which beats are downbeats (bars run on "
                                 "across sections, so a section boundary doesn't move them). 6/8, 9/8 and 12/8 count dotted-quarter beats: "
                                 "6/8 is two beats a bar, each split in three. Sections can set their own.")
        self.min_shot = QDoubleSpinBox(minimum=0.1, maximum=30, singleStep=0.25, suffix=" s")
        self.bpm_label = QLabel("Not analysed yet.")
        f.addLayout(flow(field("Detector", self.detector), field("Cut every", self.every),
                         field("Time signature", self.time_sig), field("Shortest shot", self.min_shot),
                         field("Tempo", self.bpm_label)))

        trans = QGroupBox("Transitions (tick the ones to use)")
        t = QVBoxLayout(trans)
        self.trans_list = QListWidget()
        for name, desc in self.registry.describe("transitions"):
            item = QListWidgetItem(f"{name}  ·  {desc}")
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.trans_list.addItem(item)
        self.trans_mode = QComboBox()
        self.trans_mode.addItems(["cycle", "random"])
        self.trans_dur = QDoubleSpinBox(minimum=0.05, maximum=5, singleStep=0.05, suffix=" s")
        # In time: each transition lasts its own beats (fades 1, column cascades 3) at the song's tempo.
        self.trans_unit = QComboBox(objectName="trans_unit", toolTip=(
            "In time: each transition lasts its own number of beats at the song's tempo (fades 1 beat, "
            "column cascades 3), so faster songs get quicker transitions. Fixed: every transition lasts "
            "the seconds set here."))
        self.trans_unit.addItem("In time (beats)", "beats")
        self.trans_unit.addItem("Fixed (seconds)", "seconds")
        self.trans_unit.currentIndexChanged.connect(
            lambda: self.trans_dur.setEnabled(self.trans_unit.currentData() == "seconds"))
        self.sequencer = QComboBox()
        for name, desc in self.registry.describe("sequencers"):
            self.sequencer.addItem(f"{name}: {desc}", name)
        self.sequencer.setToolTip("Used when Varied clips (below) is off.")
        # The seed fixes which footage auto-fill picks; Reshuffle rolls a new one. Placed clips never change.
        self.seq_seed = QSpinBox(minimum=0, maximum=999999, objectName="seq_seed",
                                 toolTip="Same seed, same auto-filled footage. Clips you placed never change.")
        self.seq_seed.setKeyboardTracking(False)
        reshuffle = QPushButton("Reshuffle", objectName="reshuffle",
                                toolTip="Pick different footage for every auto-filled shot.")
        reshuffle.clicked.connect(self._reshuffle)
        t.addWidget(self.trans_list, 1)
        t.addLayout(flow(field("Order", self.trans_mode), field("Length", self.trans_unit, self.trans_dur),
                         field("Clip order", self.sequencer), field("Shuffle seed", self.seq_seed, reshuffle)))

        variety = QGroupBox("Auto-fill variety (placed clips and pinned shots never change)")
        vf = QVBoxLayout(variety)
        grid = flow()
        self.variety_boxes: dict[str, QCheckBox] = {}
        for name, text, tip in VARIETY_LABELS:
            box = QCheckBox(text, objectName=f"variety_{name}", toolTip=tip)
            box.toggled.connect(self._variety_toggled)
            self.variety_boxes[name] = box
            grid.addWidget(box)
        vf.addLayout(grid)
        self.swing_amount = QDoubleSpinBox(minimum=0.5, maximum=0.75, singleStep=0.01, decimals=2,
                                           toolTip="Where a swung off-beat cut lands in its beat: 0.50 is straight, "
                                                   "0.67 is a triplet feel.")
        self.wild_box = QCheckBox("Wild Card: all of the above except Swing, whatever they're set to", objectName="variety_wild",
                                  toolTip="Turns on every kind of variety except Swing (the song's feel) without changing the toggles above, "
                                          "so turning it off brings back your own settings. Sections can override.")
        self.wild_box.toggled.connect(self._variety_toggled)
        pat_btn = QPushButton("Patterns…", objectName="patterns_btn",
                              toolTip="Edit the patterns Varied layouts uses, save your own, and pick which this "
                                      "project may use.")
        pat_btn.clicked.connect(lambda: on_patterns())
        vf.addLayout(flow(field("Swing amount", self.swing_amount), self.wild_box, pat_btn))

        lay = QVBoxLayout(self)
        lay.addWidget(beats)
        lay.addWidget(trans, 1)
        lay.addWidget(variety)

    def _variety_toggled(self, *_) -> None:
        """Wild Card greys out the individual toggles (they keep their values); varied clips the clip order."""
        wild = self.wild_box.isChecked()
        for name, box in self.variety_boxes.items():
            box.setEnabled(not wild or name not in VARIETY_TOGGLES)  # swing stays the user's call
        self.sequencer.setEnabled(not (wild or self.variety_boxes["clips"].isChecked()))

    def _reshuffle(self) -> None:
        old = self.seq_seed.value()
        new = old
        while new == old:
            new = random.randint(1, self.seq_seed.maximum())
        self.seq_seed.setValue(new)

    def load(self, p: Project) -> None:
        select_data(self.detector, p.beats.detector)
        self.every.setValue(p.beats.every)
        self.time_sig.setCurrentText(p.beats.time_signature)
        self.min_shot.setValue(p.beats.min_shot)
        pool = set(p.transitions.pool)
        for i in range(self.trans_list.count()):
            item = self.trans_list.item(i)
            item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in pool else Qt.CheckState.Unchecked)
        self.trans_mode.setCurrentText(p.transitions.mode)
        self.trans_dur.setValue(p.transitions.duration)
        select_data(self.trans_unit, p.transitions.unit)
        self.trans_dur.setEnabled(p.transitions.unit == "seconds")
        select_data(self.sequencer, p.sequencer.name)
        self.seq_seed.setValue(p.sequencer.seed or 0)
        for name, box in self.variety_boxes.items():
            box.setChecked(getattr(p.variety, name))
        self.swing_amount.setValue(p.variety.swing_amount)
        self.wild_box.setChecked(p.variety.wild)
        self._variety_toggled()

    def store(self, p: Project, base: Project) -> None:
        p.beats.detector = self.detector.currentData()
        p.beats.every = self.every.value()
        p.beats.time_signature = self.time_sig.currentText().strip() or "4/4"
        p.beats.min_shot = self.min_shot.value()
        checked = [self.trans_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.trans_list.count())
                   if self.trans_list.item(i).checkState() == Qt.CheckState.Checked]
        # Keep the project's order (it matters in "cycle" mode); newly ticked ones go at the end.
        pool = [n for n in base.transitions.pool if n in checked]
        p.transitions.pool = pool + [n for n in checked if n not in pool] or ["cut"]
        p.transitions.mode = self.trans_mode.currentText()
        p.transitions.duration = self.trans_dur.value()
        p.transitions.unit = self.trans_unit.currentData()
        p.sequencer.name = self.sequencer.currentData()
        p.sequencer.seed = self.seq_seed.value()
        for name, box in self.variety_boxes.items():
            setattr(p.variety, name, box.isChecked())
        p.variety.swing_amount = round(self.swing_amount.value(), 2)
        p.variety.wild = self.wild_box.isChecked()


class ExtrasTab(QWidget):
    """Intro, watermark, credits."""

    def __init__(self, frame_height) -> None:
        super().__init__()
        self.frame_height = frame_height  # () -> output height in px, for the readability hint
        self._credits_extra = CreditsSettings()  # credits settings the tab doesn't show (font, color, ...)
        self.intro_box = QGroupBox("Intro (played before the video)", checkable=True)
        f = QFormLayout(self.intro_box)
        self.intro_pick = FilePicker("Choose an intro clip or logo image", INTRO_FILTER)
        self.intro_pick.edit.setPlaceholderText("A video clip, or a logo image (PNG or SVG, transparency kept)")
        self.intro_pick.edit.textChanged.connect(self.update_intro_fields)
        self.intro_dur = QDoubleSpinBox(minimum=0.5, maximum=60, singleStep=0.5, suffix=" s")
        self.intro_fade = QDoubleSpinBox(minimum=0, maximum=30, singleStep=0.25, suffix=" s")
        self.intro_fade.setToolTip("Fade in from black, and back out to black, over this long.")
        self.intro_scale = QSpinBox(minimum=5, maximum=100, suffix=" %")
        self.intro_scale.setToolTip("The logo fits inside this much of the frame's width and height.")
        self.intro_bg = QLineEdit(placeholderText=INTRO_BACKGROUND)
        self.intro_bg.setToolTip("A color name (black, white, ...) or #RRGGBB.")
        self.intro_hint = QLabel(wordWrap=True)
        f.addRow("File", self.intro_pick)
        f.addRow("Length", self.intro_dur)
        f.addRow("Fade in/out", self.intro_fade)
        f.addRow("Logo size", self.intro_scale)
        f.addRow("Background", self.intro_bg)
        f.addRow("", self.intro_hint)
        self._intro_extra = IntroSettings("")  # what the tab doesn't show for a clip intro

        self.wm_box = QGroupBox("Watermark", checkable=True)
        f = QFormLayout(self.wm_box)
        self.wm_pick = FilePicker("Choose watermark image", IMAGE_FILTER)
        self.wm_pick.edit.setPlaceholderText("PNG or SVG (transparency kept), WebP or JPEG")
        self.wm_pos = QComboBox()
        for value, label in POSITIONS.items():
            self.wm_pos.addItem(label, value)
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
            sig.connect(self.update_credits_hint)

        self.credits_text.setMinimumHeight(120)
        lay = QVBoxLayout(self)
        lay.addWidget(Columns([self.intro_box, self.wm_box, self.credits_box]))
        lay.addStretch(1)

    def update_intro_fields(self) -> None:
        """The opener settings only apply to an image; a clip plays as it is."""
        image = IntroSettings(self.intro_pick.text()).is_image
        for w in (self.intro_dur, self.intro_fade, self.intro_scale, self.intro_bg):
            w.setEnabled(image)
        self.intro_hint.setText("Logo opener: fades in from black, holds, then fades to black before the video."
                                if image else "The clip plays in full before the video.")

    def update_credits_hint(self) -> None:
        """Say how long the credits run and whether they'll be readable; grey out what doesn't apply."""
        overlap = self.credits_place.currentData() == "overlap"
        self.credits_dim.setEnabled(overlap)
        self.credits_bg.setEnabled(not overlap)
        c = CreditsSettings(lines=self.credits_text.toPlainText().splitlines(), duration=self.credits_dur.value(),
                            fontsize=self.credits_size.value(), scroll=self.credits_scroll.isChecked())
        h = self.frame_height()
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

    def load(self, p: Project) -> None:
        intro = p.intro or IntroSettings("")
        self.intro_box.setChecked(p.intro is not None)
        self.intro_pick.setText(intro.path)
        self.intro_dur.setValue(intro.duration)
        self.intro_fade.setValue(INTRO_FADE if intro.fade is None else intro.fade)
        self.intro_scale.setValue(round(100 * (INTRO_SCALE if intro.scale is None else intro.scale)))
        self.intro_bg.setText(intro.background or "")
        self._intro_extra = intro
        self.update_intro_fields()
        wm = next((o for o in p.overlays if o.type == "watermark"), None)
        self.wm_box.setChecked(wm is not None)
        wo = wm.options if wm else {}
        self.wm_pick.setText(wo.get("path", ""))
        select_data(self.wm_pos, wo.get("position", "bottom-right"))
        self.wm_opacity.setValue(float(wo.get("opacity", 0.6)))
        self.wm_scale.setValue(float(wo.get("scale", 0.12)))
        c = p.credits or CreditsSettings()
        self.credits_box.setChecked(p.credits is not None)
        self.credits_text.setPlainText("\n".join(c.lines))
        self.credits_scroll.setChecked(c.scroll)
        select_data(self.credits_place, c.placement)
        self.credits_dur.setValue(c.duration)
        self.credits_size.setValue(c.fontsize)
        self.credits_dim.setValue(round(c.dim * 100))
        self.credits_bg.setText(c.background if credits_background_image(Project(credits=c)) else "")
        self._credits_extra = c

    def store(self, p: Project, base: Project) -> None:
        p.intro = None
        path = self.intro_pick.text()
        if self.intro_box.isChecked() and path:
            intro = IntroSettings(path)
            if intro.is_image:
                fade, scale = round(self.intro_fade.value(), 2), self.intro_scale.value() / 100
                intro.duration = round(self.intro_dur.value(), 2)
                # Defaults stay unset, so the project file only says what was changed.
                intro.fade = None if fade == INTRO_FADE else fade
                intro.scale = None if scale == INTRO_SCALE else scale
                intro.background = self.intro_bg.text().strip() or None
            else:
                # A clip's length is its own; keep the project's settings (duration sizes the animatic placeholder).
                ex = self._intro_extra
                intro = IntroSettings(path, ex.duration, ex.fade, ex.scale, ex.background)
            p.intro = intro
        # Keep any non-watermark overlays from the project file (e.g. from third-party plugins).
        p.overlays = [o for o in base.overlays if o.type != "watermark"]
        if self.wm_box.isChecked() and self.wm_pick.text():
            wm = next((o for o in base.overlays if o.type == "watermark"), OverlaySpec("watermark"))
            p.overlays.insert(0, OverlaySpec("watermark", {**wm.options, "path": self.wm_pick.text(),
                                                           "position": self.wm_pos.currentData(),
                                                           "opacity": round(self.wm_opacity.value(), 2),
                                                           "scale": round(self.wm_scale.value(), 3)}))
        p.credits = None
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


class OutputTab(QWidget):
    """Output: file, size, frame rate, framing, quality, and the music's fade-out and ducking."""

    resolution_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.resolutions = dict(RESOLUTIONS)  # plus a 'Custom' entry for a project's own size
        f = QFormLayout(self)
        self.out_pick = FilePicker("Save video as", "MP4 video (*.mp4)", save=True)
        self.resolution = QComboBox()
        self.resolution.addItems(list(self.resolutions))
        self.resolution.currentTextChanged.connect(lambda _t: self.resolution_changed.emit())
        self.fps = QComboBox()
        self.fps.addItems(["24", "25", "30", "50", "60"])
        self.fit = QComboBox()
        self.fit.addItem("Crop to fill the frame", "crop")
        self.fit.addItem("Letterbox (keep whole image)", "pad")
        self.crf = QSpinBox(minimum=0, maximum=51, toolTip="Lower is better quality and bigger files.")
        self.fade_out = seconds_box()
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

    def frame_height(self) -> int:
        return self.resolutions.get(self.resolution.currentText(), (0, 1080))[1]

    def load(self, p: Project) -> None:
        o = p.output
        self.out_pick.setText(o.path)
        res = next((k for k, v in self.resolutions.items() if v == (o.width, o.height)), None)
        if res is None:
            res = f"Custom ({o.width}x{o.height})"
            self.resolutions[res] = (o.width, o.height)
            self.resolution.addItem(res)
        self.resolution.setCurrentText(res)
        self.fps.setCurrentText(str(o.fps))
        select_data(self.fit, o.fit)
        self.crf.setValue(o.crf)
        self.fade_out.setValue(p.audio.fade_out)
        self.duck.setValue(round(p.audio.duck * 100))

    def store(self, p: Project, base: Project) -> None:
        w, h = self.resolutions[self.resolution.currentText()]
        p.output.path, p.output.width, p.output.height = self.out_pick.text() or "output.mp4", w, h
        p.output.fps = int(self.fps.currentText())
        p.output.fit = self.fit.currentData()
        p.output.crf = self.crf.value()
        p.audio.fade_out = self.fade_out.value()
        p.audio.duck = self.duck.value() / 100

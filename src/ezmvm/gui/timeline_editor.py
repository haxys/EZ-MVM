"""Timeline editor: see and shape the choreography of a video against its song.

Lanes, top to bottom: time ruler, sections, waveform, beat grid, shots (with transitions between
them). The editor never owns the project: it reads the live project from the main window, changes
it only through `ezmvm.edit`, and re-resolves the timeline after every edit.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PySide6.QtCore import QMimeData, QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QFont, QIcon, QKeySequence, QPainter, QPainterPath, QPen,
                           QPixmap, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ezmvm.storage import project_to_dict
from ezmvm import edit
from ezmvm.choreography import VARIETY_LABELS, Project, SectionVariety
from ezmvm.grid import SUBDIVISION_NAMES, SUBDIVISIONS, TIME_SIGNATURES, format_beats, parse_meter, tidy
from ezmvm.gui.effects_editor import EffectsEditor
from ezmvm.media import cache_dir, decode_audio, file_key, probe, thumbnail
from ezmvm.plugins import Registry
from ezmvm.render import ANALYSIS_SR, audio_window, clip_sounds, preview_mix
from ezmvm.timeline import Timeline, build_timeline

log = logging.getLogger(__name__)

try:  # Playback is optional: the editor works without a multimedia backend.
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except Exception:  # pragma: no cover
    QMediaPlayer = None

RULER, SECTIONS, WAVE, BEATS, SHOTS = 22, 30, 56, 16, 86
LANE_Y = {"ruler": 0, "sections": RULER, "wave": RULER + SECTIONS, "beats": RULER + SECTIONS + WAVE,
          "shots": RULER + SECTIONS + WAVE + BEATS}
HEIGHT = RULER + SECTIONS + WAVE + BEATS + SHOTS + 8
HANDLE = 5  # px either side of a section boundary that grabs it


@dataclass
class Analysis:
    key: tuple
    beats: np.ndarray
    duration: float
    peaks: np.ndarray  # max |amplitude| per 10 ms
    sr_peaks: int = 100


def _fmt_time(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}" if t % 1 else f"{int(t // 60)}:{int(t % 60):02d}"


class TimelineCanvas(QWidget):
    seek = Signal(float)
    shot_selected = Signal(int)
    section_selected = Signal(int)
    boundary_dragged = Signal(int, float, bool)  # timeline section index, time, finished
    context_requested = Signal(str, float, object)  # lane, time, global QPoint
    clips_dropped = Signal(int, int, list)  # shot index, slot index, file paths

    def __init__(self, registry: Registry) -> None:
        super().__init__()
        self.registry = registry
        self.tl: Timeline | None = None
        self.analysis: Analysis | None = None
        self.pps = 40.0  # pixels per second
        self.playhead = 0.0
        self.selected_shot: int | None = None
        self.selected_slot: int | None = None     # the panel clicked in the selected shot
        self.selected_section: int | None = None
        self.context_slot: tuple[int, int] | None = None  # (shot, slot) under the last right-click
        self.message = "Choose a song on the first tab to start."
        self.subdivision = 1  # grid lines drawn between beats (1 = none, 2 = halves, 4 = quarters)
        self._drag: int | None = None
        self.thumbs: dict[str, QPixmap] = {}   # clip path -> thumbnail, filled by the editor
        self.drop_target: tuple[int, int] | None = None
        self.setAcceptDrops(True)
        self.setMinimumHeight(HEIGHT)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    # ------------------------------------------------------------ geometry
    def x(self, t: float) -> float:
        return 8 + t * self.pps

    def t(self, x: float) -> float:
        return max(0.0, (x - 8) / self.pps)

    def set_data(self, tl: Timeline | None, analysis: Analysis | None) -> None:
        self.tl, self.analysis = tl, analysis
        duration = tl.duration if tl else 0
        self.setFixedSize(int(self.x(duration) + 40), HEIGHT)
        self.update()

    def set_zoom(self, pps: float) -> None:
        self.pps = float(np.clip(pps, 4, 600))
        self.set_data(self.tl, self.analysis)

    def lane_at(self, y: float) -> str:
        for name in ("shots", "beats", "wave", "sections"):
            if y >= LANE_Y[name]:
                return name
        return "ruler"

    def boundary_near(self, x: float) -> int | None:
        if not self.tl:
            return None
        for i, sec in enumerate(self.tl.sections[1:], start=1):
            if abs(self.x(sec.start) - x) <= HANDLE:
                return i
        return None

    # ------------------------------------------------------------ painting
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        p.fillRect(self.rect(), pal.base())
        if not self.tl:
            p.setPen(pal.text().color())
            p.drawText(self.rect().adjusted(16, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.message)
            return
        self._paint_ruler(p)
        self._paint_sections(p)
        self._paint_wave(p)
        self._paint_beats(p)
        self._paint_shots(p)
        x = self.x(self.playhead)
        p.setPen(QPen(QColor("#e53935"), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, HEIGHT))

    def _paint_ruler(self, p: QPainter) -> None:
        text = self.palette().text().color()
        p.setPen(text)
        p.setFont(QFont(self.font().family(), 8))
        step = next(s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120) if s * self.pps >= 60)
        t = 0.0
        while t <= self.tl.duration:
            x = self.x(t)
            p.drawLine(QPointF(x, RULER - 6), QPointF(x, RULER))
            p.drawText(QPointF(x + 2, RULER - 8), _fmt_time(t))
            t += step

    def _paint_sections(self, p: QPainter) -> None:
        y = LANE_Y["sections"]
        p.setFont(QFont(self.font().family(), 9, QFont.Bold))
        for i, sec in enumerate(self.tl.sections):
            r = QRectF(self.x(sec.start), y + 2, (sec.end - sec.start) * self.pps, SECTIONS - 4)
            p.fillRect(r, QColor(sec.color))
            if i == self.selected_section:
                p.setPen(QPen(self.palette().highlight().color(), 3))
                p.drawRect(r.adjusted(1, 1, -1, -1))
            p.setPen(Qt.white)
            bpm = f"  {sec.bpm:.0f} BPM" if sec.bpm else ""
            p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, f"{sec.name}{bpm}  {sec.meter}")
            if i > 0:  # drag handle
                p.fillRect(QRectF(r.left() - 2, y, 4, SECTIONS), QColor("white"))

    def _paint_wave(self, p: QPainter) -> None:
        a = self.analysis
        y0, h = LANE_Y["wave"], WAVE
        mid = y0 + h / 2
        p.setPen(QPen(self.palette().mid().color(), 1))
        p.drawLine(QPointF(self.x(0), mid), QPointF(self.x(self.tl.duration), mid))
        if a is None or not len(a.peaks):
            return
        scale = (h / 2 - 3) / max(1e-6, float(a.peaks.max()))
        color = self.palette().text().color()
        color.setAlpha(150)
        p.setPen(QPen(color, 1))
        bins_per_px = a.sr_peaks / self.pps
        for px in range(int(self.x(0)), int(self.x(a.duration))):
            t0 = self.t(px)
            i0 = int(t0 * a.sr_peaks)
            i1 = max(i0 + 1, int(i0 + bins_per_px))
            v = float(a.peaks[i0:i1].max()) * scale if i0 < len(a.peaks) else 0
            p.drawLine(QPointF(px, mid - v), QPointF(px, mid + v))

    def _paint_beats(self, p: QPainter) -> None:
        y0 = LANE_Y["beats"]
        color = self.palette().text().color()
        faint = QColor(color)
        faint.setAlpha(90)
        for sec in self.tl.sections:
            # Subdivisions: short faint ticks, only when zoomed in far enough to tell them apart.
            beats = np.asarray(sec.beats, dtype=float)
            if self.subdivision > 1 and len(beats) > 1 and np.median(np.diff(beats)) * self.pps / self.subdivision >= 5:
                p.setPen(QPen(faint, 1))
                for t in sec.grid.ticks(self.subdivision):
                    x = self.x(float(t))
                    p.drawLine(QPointF(x, y0 + BEATS / 2), QPointF(x, y0 + BEATS - 3))
            p.setPen(QPen(color, 1))
            for b in beats:
                x = self.x(float(b))
                p.drawLine(QPointF(x, y0 + 5), QPointF(x, y0 + BEATS - 3))
            # Downbeats (the first beat of each bar): full height, thicker, numbered when there's room.
            downs = np.asarray(sec.downbeats, dtype=float)
            numbered = len(downs) > 1 and np.median(np.diff(downs)) * self.pps >= 28
            p.setFont(QFont(self.font().family(), 7))
            for n, b in enumerate(downs, start=1):
                x = self.x(float(b))
                p.setPen(QPen(color, 2))
                p.drawLine(QPointF(x, y0 + 1), QPointF(x, y0 + BEATS - 1))
                if numbered:
                    p.setPen(color)
                    p.drawText(QPointF(x + 3, y0 + 8), str(n))
        cuts = {round(s.start, 3) for s in self.tl.shots}
        p.setPen(QPen(QColor("#e5a400"), 2))
        for c in cuts:
            x = self.x(c)
            p.drawLine(QPointF(x, y0), QPointF(x, y0 + BEATS))

    def _layout_icon(self, p: QPainter, layout: str, rect: QRectF) -> None:
        try:
            panels = self.registry.create("layouts", layout).panels(160, 90)
        except Exception:
            return
        sx, sy = rect.width() / 160, rect.height() / 90
        p.setPen(QPen(QColor(255, 255, 255, 220), 1))
        p.setBrush(QColor(0, 0, 0, 60))
        for pn in panels:
            p.drawRect(QRectF(rect.left() + pn.x * sx, rect.top() + pn.y * sy, pn.w * sx, pn.h * sy))
        p.setBrush(Qt.NoBrush)

    def _panel_rects(self, layout: str, r: QRectF):
        try:
            panels = self.registry.create("layouts", layout).panels(160, 90)
        except Exception:
            return []
        sx, sy = r.width() / 160, r.height() / 90
        return [(pn, QRectF(r.left() + pn.x * sx, r.top() + pn.y * sy, pn.w * sx, pn.h * sy)) for pn in panels]

    def _paint_panels(self, p: QPainter, k: int, shot, r: QRectF) -> None:
        """Clip thumbnails in each panel of the shot (mirrored where the layout mirrors), and the drop target."""
        for pn, pr in self._panel_rects(shot.layout, r):
            slot = shot.slots[pn.slot] if pn.slot < len(shot.slots) else None
            pix = self.thumbs.get(str(slot.clip)) if slot and slot.clip else None
            if pix is not None and not pix.isNull() and pr.width() > 4:
                # Scale to cover the panel, crop the centre.
                scale = max(pr.width() / pix.width(), pr.height() / pix.height())
                sw, sh = pr.width() / scale, pr.height() / scale
                src = QRectF((pix.width() - sw) / 2, (pix.height() - sh) / 2, sw, sh)
                p.save()
                p.setClipRect(pr)
                if pn.hflip:
                    p.translate(pr.left() + pr.right(), 0)
                    p.scale(-1, 1)
                p.drawPixmap(pr, pix, src)
                p.restore()
            if self.drop_target == (k, pn.slot):
                p.fillRect(pr, QColor(255, 255, 255, 140))

    def slot_at(self, x: float, y: float) -> tuple[int, int] | None:
        """(shot, slot) under a point in the shots lane, or None."""
        if not self.tl or self.lane_at(y) != "shots":
            return None
        k = edit.shot_at(self.tl, self.t(x))
        shot = self.tl.shots[k]
        r = QRectF(self.x(shot.start) + 1, LANE_Y["shots"] + 4, (shot.end - shot.start) * self.pps - 2, SHOTS - 30)
        for pn, pr in reversed(self._panel_rects(shot.layout, r)):  # the topmost panel wins
            if pr.contains(QPointF(x, min(max(y, pr.top() + 1), pr.bottom() - 1))):
                return k, pn.slot
        return k, 0

    # ------------------------------------------------------------ drag and drop
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        pos = e.position()
        self.drop_target = self.slot_at(pos.x(), pos.y())
        self.update()
        if self.drop_target is not None:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, _e) -> None:
        self.drop_target = None
        self.update()

    def dropEvent(self, e) -> None:
        target = self.slot_at(e.position().x(), e.position().y())
        self.drop_target = None
        self.update()
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if target is not None and paths:
            e.acceptProposedAction()
            self.clips_dropped.emit(target[0], target[1], paths)

    def _paint_shots(self, p: QPainter) -> None:
        y0 = LANE_Y["shots"] + 4
        h = SHOTS - 30
        p.setFont(QFont(self.font().family(), 8))
        for k, shot in enumerate(self.tl.shots):
            r = QRectF(self.x(shot.start) + 1, y0, (shot.end - shot.start) * self.pps - 2, h)
            color = QColor(shot.slots[0].color if shot.slots else self.tl.sections[shot.section].color)
            p.fillRect(r, color)
            self._paint_panels(p, k, shot, r)
            pinned = shot.spec_index is not None
            pen = QPen(QColor("white") if pinned else QColor(255, 255, 255, 120), 2 if pinned else 1)
            if not pinned:
                pen.setStyle(Qt.DashLine)
            if k == self.selected_shot:
                pen = QPen(self.palette().highlight().color(), 3)
            p.setPen(pen)
            p.drawRect(r.adjusted(1, 1, -1, -1))
            if r.width() > 40:
                self._layout_icon(p, shot.layout, QRectF(r.left() + 5, r.top() + 5, 32, 18))
            if r.width() > 48 and shot.effects:
                fx = QRectF(r.right() - 40, r.top() + 4, 18, 16)  # this shot has effects
                p.fillRect(fx, QColor(0, 0, 0, 150))
                p.setPen(Qt.white)
                p.drawText(fx, Qt.AlignCenter, "fx")
            if r.width() > 24 and any(s.audio and s.clip for s in shot.slots):
                badge = QRectF(r.right() - 20, r.top() + 4, 16, 16)  # this shot plays clip sound
                p.fillRect(badge, QColor(0, 0, 0, 150))
                p.setPen(Qt.white)
                p.drawText(badge, Qt.AlignCenter, "♪")
            if r.width() > 50 and not any(s.clip and str(s.clip) in self.thumbs for s in shot.slots):
                p.setPen(Qt.white)
                labels = " | ".join(s.clip.name if s.clip else s.label for s in shot.slots)
                p.drawText(r.adjusted(5, 26, -4, -2), Qt.AlignTop | Qt.AlignLeft | Qt.TextWordWrap, labels)
        # Transitions: a band as long as the transition, a diamond on the cut, and its name.
        ty = y0 + h + 4
        metrics = p.fontMetrics()
        for k, shot in enumerate(self.tl.shots[:-1]):
            x = self.x(shot.end)
            if shot.transition_duration > 0:
                band = QRectF(x, y0, shot.transition_duration * self.pps, h)
                p.fillRect(band, QColor(255, 255, 255, 70))
            path = QPainterPath()
            path.moveTo(x, ty)
            path.lineTo(x + 5, ty + 5)
            path.lineTo(x, ty + 10)
            path.lineTo(x - 5, ty + 5)
            path.closeSubpath()
            p.fillPath(path, QColor("#e5a400"))
            # Name, shortened to fit before the next transition's diamond.
            room = self.x(self.tl.shots[k + 1].end) - x - 14 if k + 2 < len(self.tl.shots) else 200
            name = metrics.elidedText(shot.transition or "", Qt.ElideRight, int(room))
            if room > 18:
                p.setPen(self.palette().text().color())
                p.drawText(QPointF(x + 7, ty + 9), name)

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e) -> None:
        if not self.tl:
            return
        pos = e.position()
        lane, t = self.lane_at(pos.y()), self.t(pos.x())
        if e.button() == Qt.RightButton:
            self.context_slot = self.slot_at(pos.x(), pos.y())
            self.context_requested.emit(lane, t, e.globalPosition().toPoint())
            return
        if lane == "sections":
            b = self.boundary_near(pos.x())
            if b is not None:
                self._drag = b
                return
            self.section_selected.emit(edit.section_at(self.tl, t))
        elif lane == "shots":
            hit = self.slot_at(pos.x(), pos.y())
            self.selected_slot = hit[1] if hit else None
            self.shot_selected.emit(edit.shot_at(self.tl, t))
        else:
            self.seek.emit(t)

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        if self._drag is not None:
            self.boundary_dragged.emit(self._drag, self.t(pos.x()), False)
            return
        near = self.lane_at(pos.y()) == "sections" and self.boundary_near(pos.x()) is not None
        self.setCursor(Qt.SizeHorCursor if near else Qt.ArrowCursor)

    def mouseReleaseEvent(self, e) -> None:
        if self._drag is not None:
            self.boundary_dragged.emit(self._drag, self.t(e.position().x()), True)
            self._drag = None

    def mouseDoubleClickEvent(self, e) -> None:
        if self.tl and self.lane_at(e.position().y()) == "sections":
            self.context_requested.emit("rename", self.t(e.position().x()), None)


class Inspector(QStackedWidget):
    """Property panel for the selected section or shot. Emits edits as functions on the project."""

    changed = Signal(object, bool)  # fn(project, timeline) -> None, needs_pin

    def __init__(self, registry: Registry) -> None:
        super().__init__()
        self.registry = registry
        self._loading = False
        self._shot: int | None = None
        self._section_spec: int | None = None
        self._section_color = "#888888"
        self._meter_shown: str | None = None
        self.setMinimumWidth(280)
        empty = QLabel("Click a section or a shot to edit it.\n\nRight-click the section lane to add "
                       "or remove sections. Drag the white handles to move them.")
        empty.setWordWrap(True)
        empty.setAlignment(Qt.AlignTop)
        self.addWidget(empty)
        self.addWidget(self._build_section_page())
        self.addWidget(self._build_shot_page())

    # ------------------------------------------------------------ section page
    def _build_section_page(self) -> QWidget:
        w = QGroupBox("Section")
        f = QFormLayout(w)
        self.s_name = QLineEdit()
        self.s_bpm = QDoubleSpinBox(minimum=0, maximum=400, decimals=2, singleStep=0.5)
        self.s_bpm.setSpecialValueText("detect")
        self.s_meter = QComboBox(editable=True)
        self.s_meter.addItem("", None)  # placeholder text shows the project's
        for ts in TIME_SIGNATURES:
            self.s_meter.addItem(ts, ts)
        self.s_meter.setToolTip("Beats per bar for this section (bars count from its first beat). Leave empty "
                                "for the project's time signature (Beats & transitions tab). 6/8, 9/8 and 12/8 count dotted-"
                                "quarter beats, so 6/8 has two beats a bar, each split in three.")
        self.s_every = QSpinBox(minimum=0, maximum=64)
        self.s_every.setSpecialValueText("default")
        self.s_layout = QComboBox()
        self.s_layout.addItems(self.registry.names("layouts"))
        self.s_pattern = QComboBox()
        self.s_pattern.addItem("None: every shot gets new clips", None)
        self.s_pattern.addItem("Alternate sides: keep the middle playing, swap left, then right...", "alternate")
        self.s_pattern.setToolTip("For generated shots. With a triptych and 1 beat per cut, the centre clip plays "
                                  "on while the left and right thirds take turns swapping to a new clip. "
                                  "Uses panel_drop unless you pick transitions (the panel_* ones swap only "
                                  "the changing third).")
        self.s_trans = QListWidget()
        self.s_trans.setMaximumHeight(140)
        for name in self.registry.names("transitions"):
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.s_trans.addItem(item)
        self.s_color = QPushButton("Color…")
        self.s_info = QLabel()
        self.s_info.setWordWrap(True)
        f.addRow("Name", self.s_name)
        f.addRow("Tempo (BPM)", self.s_bpm)
        f.addRow("Time signature", self.s_meter)
        f.addRow("Cut every N beats", self.s_every)
        f.addRow("Layout", self.s_layout)
        f.addRow("Pattern", self.s_pattern)
        f.addRow("Transitions\n(none = global)", self.s_trans)
        # Variety overrides: a partly-checked box follows the project's setting (Settings tab).
        vbox = QVBoxLayout()
        self.s_variety: dict[str, QCheckBox] = {}
        for name, text, tip in (*VARIETY_LABELS, ("wild", "Wild Card", "Every kind of variety except Swing on in this section.")):
            box = QCheckBox(text, objectName=f"s_variety_{name}", tristate=True,
                            toolTip=tip + "\nPartly checked: same as the project (Settings tab).")
            box.stateChanged.connect(lambda _s, n=name: self._variety_edited(n))
            self.s_variety[name] = box
            vbox.addWidget(box)
        f.addRow("Variety", vbox)
        self.s_patterns = QListWidget(objectName="s_patterns")
        self.s_patterns.setMaximumHeight(140)
        self.s_patterns.setToolTip("Patterns this section's Varied layouts may use. None ticked: the project's "
                                   "choice (Beats & transitions > Patterns…).")
        f.addRow("Patterns\n(none = project)", self.s_patterns)
        f.addRow("", self.s_color)
        self.s_effects = EffectsEditor(self.registry)
        f.addRow("Effects\n(every shot)", self.s_effects)
        f.addRow(self.s_info)
        _commit_on_finish(self.s_bpm, self.s_every)

        def setter(attr, getter):
            return lambda *_: self._emit_section(lambda spec: setattr(spec, attr, getter()))

        self.s_name.editingFinished.connect(setter("name", lambda: self.s_name.text().strip() or "Section"))
        self.s_bpm.valueChanged.connect(setter("bpm", lambda: self.s_bpm.value() or None))
        self.s_every.valueChanged.connect(setter("every", lambda: self.s_every.value() or None))
        self.s_meter.lineEdit().editingFinished.connect(self._meter_edited)
        self.s_meter.activated.connect(lambda _i: self._meter_edited())
        self.s_layout.currentTextChanged.connect(setter("layout", self.s_layout.currentText))
        self.s_pattern.currentIndexChanged.connect(setter("pattern", self.s_pattern.currentData))
        self.s_trans.itemChanged.connect(setter("transitions", lambda: [
            self.s_trans.item(i).text() for i in range(self.s_trans.count())
            if self.s_trans.item(i).checkState() == Qt.Checked] or None))
        self.s_patterns.itemChanged.connect(lambda _i: self._patterns_edited())
        self.s_color.clicked.connect(self._pick_color)
        self.s_effects.edited.connect(setter("effects", lambda: self.s_effects.specs() or None))
        return w

    def _patterns_edited(self) -> None:
        ticked = [self.s_patterns.item(i).text() for i in range(self.s_patterns.count())
                  if self.s_patterns.item(i).checkState() == Qt.Checked] or None

        def apply(spec):
            v = spec.variety or SectionVariety()
            v.patterns = ticked
            spec.variety = None if all(getattr(v, f) is None for f in vars(v)) else v
        self._emit_section(apply)

    def _variety_edited(self, name: str) -> None:
        state = self.s_variety[name].checkState()
        value = None if state == Qt.PartiallyChecked else state == Qt.Checked

        def apply(spec):
            v = spec.variety or SectionVariety()
            setattr(v, name, value)
            spec.variety = None if all(getattr(v, f) is None for f in vars(v)) else v
        self._emit_section(apply)

    def _meter_edited(self) -> None:
        text = self.s_meter.currentText().strip()
        try:
            value = str(parse_meter(text)) if text else None
        except ValueError:
            self.s_meter.setStyleSheet("color: #d32f2f")
            return
        self.s_meter.setStyleSheet("")
        if value != self._meter_shown:
            self._meter_shown = value
            self._emit_section(lambda spec: setattr(spec, "time_signature", value))

    def _pick_color(self) -> None:
        c = QColorDialog.getColor(QColor(self._section_color), self, "Section color")
        if c.isValid():
            self._emit_section(lambda spec: setattr(spec, "color", c.name()))

    def _emit_section(self, fn: Callable) -> None:
        if self._loading or self._section_spec is None:
            return
        i = self._section_spec
        self.changed.emit(lambda project, tl: fn(project.sections[i]), False)

    def show_section(self, project: Project, tl: Timeline, index: int) -> None:
        sec = tl.sections[index]
        spec = project.sections[sec.spec_index]
        self._section_spec, self._section_color = sec.spec_index, sec.color
        self._loading = True
        self.s_name.setText(spec.name)
        self.s_bpm.setValue(spec.bpm or 0)
        self._meter_shown = spec.time_signature
        self.s_meter.setCurrentText(spec.time_signature or "")
        self.s_meter.lineEdit().setPlaceholderText(f"project ({project.beats.time_signature})")
        self.s_meter.setStyleSheet("")
        self.s_every.setValue(spec.every or 0)
        self.s_layout.setCurrentText(spec.layout)
        self.s_pattern.setCurrentIndex(max(0, self.s_pattern.findData(spec.pattern)) if spec.pattern else 0)
        pool = set(spec.transitions or [])
        for i in range(self.s_trans.count()):
            it = self.s_trans.item(i)
            it.setCheckState(Qt.Checked if it.text() in pool else Qt.Unchecked)
        self.s_effects.set_specs(spec.effects or [])
        from ezmvm.patterns import available
        own = set(spec.variety.patterns or []) if spec.variety else set()
        self.s_patterns.clear()
        for name in available(project):
            it = QListWidgetItem(name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if name in own else Qt.Unchecked)
            self.s_patterns.addItem(it)
        for name, box in self.s_variety.items():
            own = getattr(spec.variety, name, None) if spec.variety else None
            box.setCheckState(Qt.PartiallyChecked if own is None else Qt.Checked if own else Qt.Unchecked)
        pinned = len(spec.shots)
        detected = f"{sec.bpm:.1f} BPM" if sec.bpm else "no beat found"
        self.s_info.setText(f"{_fmt_time(sec.start)} to {_fmt_time(sec.end)}, {len(sec.beats)} beats in "
                            f"{len(sec.downbeats)} bars of {sec.meter} ({detected}). {pinned} pinned shot(s).")
        self._loading = False
        self.setCurrentIndex(1)

    # ------------------------------------------------------------ shot page
    def _build_shot_page(self) -> QWidget:
        w = QGroupBox("Shot")
        lay = QVBoxLayout(w)
        f = QFormLayout()
        self.h_info = QLabel()
        self.h_info.setWordWrap(True)
        self.h_beats = QDoubleSpinBox(minimum=0.25, maximum=256, decimals=2, singleStep=1)
        self.h_beats.setToolTip("Fractions cut between beats: 2.5 ends on the half beat after the 2nd beat. "
                                "The arrows step by the timeline grid (toolbar).")
        self.h_layout = QComboBox()
        self.h_layout.addItems(self.registry.names("layouts"))
        self.h_trans = QComboBox()
        self.h_trans.addItem("(automatic)", None)
        for name in self.registry.names("transitions"):
            self.h_trans.addItem(name, name)
        self.h_dur = QDoubleSpinBox(minimum=0, maximum=5, singleStep=0.05, decimals=2, suffix=" s")
        self.h_dur.setSpecialValueText("default")
        f.addRow(self.h_info)
        f.addRow("Length (beats)", self.h_beats)
        f.addRow("Layout", self.h_layout)
        f.addRow("Transition out", self.h_trans)
        f.addRow("Transition length", self.h_dur)
        _commit_on_finish(self.h_beats, self.h_dur)
        lay.addLayout(f)
        fx = QGroupBox("Effects")
        fx_lay = QVBoxLayout(fx)
        self.h_fx_note = QLabel()
        self.h_fx_note.setWordWrap(True)
        self.h_effects = EffectsEditor(self.registry)
        self.h_fx_reset = QPushButton("Use the section's effects")
        fx_lay.addWidget(self.h_fx_note)
        fx_lay.addWidget(self.h_effects)
        fx_lay.addWidget(self.h_fx_reset)
        lay.addWidget(fx)
        self.h_slots = QVBoxLayout()
        lay.addLayout(self.h_slots)
        self.h_unpin = QPushButton("Unpin (let the section generate this shot again)")
        lay.addWidget(self.h_unpin)
        lay.addStretch(1)

        self.h_beats.valueChanged.connect(lambda v: self._emit_shot(lambda s: setattr(s, "beats", tidy(v))))
        self.h_layout.currentTextChanged.connect(lambda v: self._emit_shot(lambda s: setattr(s, "layout", v)))
        self.h_trans.currentIndexChanged.connect(
            lambda _: self._emit_shot(lambda s: setattr(s, "transition", self.h_trans.currentData())))
        self.h_dur.valueChanged.connect(
            lambda v: self._emit_shot(lambda s: setattr(s, "transition_duration", v or None)))
        self.h_unpin.clicked.connect(self._unpin)
        self.h_effects.edited.connect(lambda: self._emit_shot(lambda s: setattr(s, "effects", self.h_effects.specs())))
        self.h_fx_reset.clicked.connect(lambda: self._emit_shot(lambda s: setattr(s, "effects", None)))
        return w

    def _emit_shot(self, fn: Callable) -> None:
        if self._loading or self._shot is None:
            return
        k = self._shot

        def apply(project, tl):
            sec_i, shot_i = edit.pin_shot(project, tl, k)
            fn(project.sections[sec_i].shots[shot_i])
        self.changed.emit(apply, True)

    def _unpin(self) -> None:
        k = self._shot
        if k is None:
            return

        def apply(project, tl):
            shot = tl.shots[k]
            if shot.spec_index is not None:
                edit.unpin_shots_from(project, tl.sections[shot.section].spec_index, shot.spec_index)
        self.changed.emit(apply, False)

    def show_shot(self, project: Project, tl: Timeline, index: int) -> None:
        from ezmvm.gui.app import FilePicker, VIDEO_FILTER  # local import avoids a cycle
        shot = tl.shots[index]
        self._shot = index
        refocus = self._focused_slot_field()
        self._loading = True
        beats = edit._beats_in(tl, index)
        state = "pinned" if shot.spec_index is not None else "generated (editing pins it)"
        trans = f", then {shot.transition} ({shot.transition_duration:.2f}s)" if shot.transition else ""
        self.h_info.setText(f"{tl.sections[shot.section].name}: {_fmt_time(shot.start)} to "
                            f"{_fmt_time(shot.end)} ({shot.end - shot.start:.2f}s, {format_beats(beats)} beats)"
                            f"{trans}. {state}.")
        sub = max(1, project.beats.subdivision)
        self.h_beats.setSingleStep(1 / sub)
        self.h_beats.setMinimum(round(1 / sub, 2) if sub > 1 else 1)
        self.h_beats.setValue(max(self.h_beats.minimum(), beats))
        self.h_layout.setCurrentText(shot.layout)
        spec_shot = None
        if shot.spec_index is not None:
            spec_shot = project.sections[tl.sections[shot.section].spec_index].shots[shot.spec_index]
        explicit_trans = spec_shot.transition if spec_shot else None
        self.h_trans.setCurrentIndex(max(0, self.h_trans.findData(explicit_trans)) if explicit_trans else 0)
        self.h_dur.setValue((spec_shot.transition_duration or 0) if spec_shot else 0)
        self.h_unpin.setEnabled(shot.spec_index is not None)
        own = spec_shot is not None and spec_shot.effects is not None
        self.h_effects.set_specs(shot.effects)
        self.h_fx_reset.setEnabled(own)
        self.h_fx_note.setText("" if own else "Same as the section. Changing them here sets them for this shot only.")
        self.h_fx_note.setVisible(not own)

        while self.h_slots.count():
            item = self.h_slots.takeAt(0)
            old = item.widget()
            if old is not None:
                old.hide()  # deleteLater alone leaves it painted until the next event loop
                old.setParent(None)
                old.deleteLater()
        names = self.registry.get("layouts", shot.layout).slots
        for j, slot_name in enumerate(names):
            box = QGroupBox(f"Slot: {slot_name}")
            g = QFormLayout(box)
            spec_slot = spec_shot.slots[j] if spec_shot and j < len(spec_shot.slots) else None
            label = QLineEdit(spec_slot.label if spec_slot and spec_slot.label else "")
            label.setPlaceholderText(shot.slots[j].label if j < len(shot.slots) else "")
            clip = FilePicker("Choose clip", VIDEO_FILTER)
            clip.setText(spec_slot.clip if spec_slot and spec_slot.clip else "")
            start = QDoubleSpinBox(minimum=0, maximum=24 * 3600, decimals=2, suffix=" s")
            start.setValue(spec_slot.start if spec_slot else 0)
            _commit_on_finish(start)
            g.addRow("Label", label)
            follow = QComboBox()
            follow.addItem("No: its own clip", None)
            if index > 0:
                for prev_name in self.registry.get("layouts", tl.shots[index - 1].layout).slots:
                    follow.addItem(f"Yes: the previous shot's '{prev_name}' slot", prev_name)
            follow.setToolTip("Keep playing a clip from the previous shot, from where it left off, at the same "
                              "speed and in the same place on screen, so the new panel shows a window of it. Use it so the "
                              "halves of a split carry on through squeeze_in, or to drop clips in over a full-frame one.")
            follow.setCurrentIndex(max(0, follow.findData(spec_slot.follow)) if spec_slot and spec_slot.follow else 0)
            follow.setEnabled(follow.count() > 1)
            g.addRow("Continues", follow)
            g.addRow("Clip", clip)
            g.addRow("Clip starts at", start)
            sync = QCheckBox("Line up marked beats with the music")
            sync.setToolTip("Move the in-point (and nudge the speed up to 10%) so the clip's marked visual "
                            "beats land on the music's beats. Untick to keep the in-point exactly as set.")
            sync.setChecked(not (spec_slot and spec_slot.sync is False))
            g.addRow("Beat sync", sync)
            resolved = shot.slots[j] if j < len(shot.slots) else None
            if resolved is not None and resolved.clip is not None and resolved.sync:
                marked = next((c.beats for c in project.clips
                               if str(project.resolve(c.path)) == str(resolved.clip)), [])
                if marked:
                    text = (f"{resolved.beat_hits} marked beat{'s' if resolved.beat_hits != 1 else ''} on the "
                            f"beat; plays from {resolved.start:.2f}s")
                    if abs(resolved.rate - 1.0) > 1e-3:
                        text += f" at {resolved.rate * 100:.0f}% speed"
                    if resolved.time_map is None:
                        g.addRow("", QLabel(text))
            if resolved is not None and resolved.time_map is not None:
                tm = resolved.time_map
                g.addRow("", QLabel(f"Speed ramp: {tm.segments[0].speed:g}x, then {tm.segments[-1].speed:g}x from "
                                    f"{tm.landing:.2f}s into the shot (clip moment {tm.source_at(tm.landing):.2f}s)"))
            sound = QCheckBox("Play the clip's own sound with the music")
            sound.setToolTip("Mix this clip's audio over the song for this shot. It follows beat-sync speed "
                             "changes (pitch kept) and fades with the transitions.")
            sound.setChecked(bool(spec_slot and spec_slot.audio))
            vol = QSpinBox(minimum=0, maximum=400, singleStep=10, suffix=" %")
            _commit_on_finish(vol)
            vol.setValue(round((spec_slot.volume if spec_slot and spec_slot.volume is not None else 1.0) * 100))
            vol.setEnabled(sound.isChecked())
            row = QHBoxLayout()
            row.addWidget(sound)
            row.addWidget(vol)
            g.addRow("Sound", row)
            if resolved is not None and resolved.clip is not None and not probe(resolved.clip).has_audio:
                sound.setEnabled(sound.isChecked())  # still allow turning a stale setting off
                vol.setEnabled(False)
                g.addRow("", QLabel("This clip has no sound."))
            sound.toggled.connect(lambda on, j=j: self._emit_shot(
                lambda s: edit.set_slot(s, j, audio=True if on else None)))
            vol.valueChanged.connect(lambda v, j=j: self._emit_shot(
                lambda s: edit.set_slot(s, j, volume=None if v == 100 else v / 100)))
            sync.toggled.connect(lambda on, j=j: self._emit_shot(
                lambda s: edit.set_slot(s, j, sync=None if on else False)))
            label.editingFinished.connect(lambda j=j, w=label: self._emit_shot(
                lambda s: edit.set_slot(s, j, label=w.text().strip() or None)))
            clip.edit.editingFinished.connect(lambda j=j, w=clip: self._emit_shot(
                lambda s: edit.set_slot(s, j, clip=w.text() or None)))
            clip.edit.textChanged.connect(lambda _t, j=j, w=clip: self._emit_shot(
                lambda s: edit.set_slot(s, j, clip=w.text() or None)) if not w.edit.hasFocus() else None)
            start.valueChanged.connect(lambda v, j=j: self._emit_shot(lambda s: edit.set_slot(s, j, start=v)))
            following = follow.currentData() is not None
            for w in (clip, start, sync):
                w.setEnabled(not following)
            for name, w in (("label", label), ("follow", follow), ("clip", clip.edit), ("start", start),
                            ("sync", sync), ("sound", sound), ("volume", vol)):
                w.setObjectName(f"slot{j}.{name}")
            follow.currentIndexChanged.connect(lambda _i, j=j, w=follow: self._emit_shot(
                lambda s: edit.set_slot(s, j, follow=w.currentData())))
            self.h_slots.addWidget(box)
        self._loading = False
        self.setCurrentIndex(2)
        if refocus:
            target = self.findChild(QWidget, refocus)
            if target is not None and target.isEnabled():
                target.setFocus(Qt.OtherFocusReason)

    def _focused_slot_field(self) -> str | None:
        """The name of the slot field that has keyboard focus, so it can get it back after a rebuild."""
        from PySide6.QtWidgets import QApplication
        w = QApplication.focusWidget()
        while w is not None and w is not self:
            if w.objectName().startswith("slot"):
                return w.objectName()
            w = w.parentWidget()
        return None

    def clear(self) -> None:
        self._shot = None
        self._section_spec = None
        self.setCurrentIndex(0)


def _commit_on_finish(*spins) -> None:
    """Make number fields report a value only when it is committed (Enter, Tab, leaving the field, the arrows),
    not on every keystroke: each value rebuilds the timeline, and typing "12" must not pass through 1."""
    for s in spins:
        s.setKeyboardTracking(False)


class ThumbLoader(QObject):
    """Makes clip thumbnails on a background thread; `ready` fires on the GUI thread.

    Thumbnails are kept in <cache_dir>/thumbs, named after the clip's path, modification time and size, so
    reopening the app (or the timeline) reuses them and an edited clip gets a new one.
    """

    ready = Signal(str, str)  # clip path, image path

    def __init__(self) -> None:
        super().__init__()
        from concurrent.futures import ThreadPoolExecutor
        self.dir = cache_dir() / "thumbs"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.dir = Path(tempfile.mkdtemp(prefix="ezmvm-thumbs-"))
        self.pool = ThreadPoolExecutor(2)
        self.requested: set[str] = set()

    def request(self, path: str) -> None:
        if path in self.requested:
            return
        try:
            key = file_key(path)
        except OSError:
            return  # missing clip: no thumbnail
        self.requested.add(path)
        dst = self.dir / f"{hashlib.sha1(key.encode()).hexdigest()}.jpg"
        if dst.exists():
            self.ready.emit(path, str(dst))  # cached: show it straight away
            return

        def work():
            try:
                tmp = dst.with_name(f"{dst.stem}.{threading.get_ident()}.part.jpg")
                thumbnail(path, tmp)
                os.replace(tmp, dst)
                self.ready.emit(path, str(dst))
            except Exception as exc:  # unreadable clip: no thumbnail
                log.warning("No thumbnail for %s: %s", path, exc)
        self.pool.submit(work)


class ClipBin(QListWidget):
    """The project's clips, draggable onto shots. Shows orientation and how often each clip is used."""

    def __init__(self) -> None:
        super().__init__()
        self.setViewMode(QListWidget.IconMode)
        self.setIconSize(QSize(128, 72))
        self.setGridSize(QSize(150, 118))
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setWordWrap(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)

    def mimeData(self, items):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(it.data(Qt.UserRole)) for it in items])
        return data

    def populate(self, entries: list[BinEntry], thumbs: dict[str, QPixmap], need: float | None = None,
                 shape: str = "all") -> None:
        """Show the clips of one shape ("all", "vertical", "square", "horizontal").

        Clips placed in the project's shots come first (in bold), then the rest. With `need` (seconds of
        footage the selected shot or slot needs), clips too short for it are dimmed and listed after the
        ones that fit. Within each group the order is the project's.
        """
        from pathlib import Path as _P
        selected = {it.data(Qt.UserRole) for it in self.selectedItems()}
        self.clear()
        shown = [e for e in entries if shape == "all" or e.shape == shape]
        short = {e.path for e in shown if need is not None and e.usable is not None and e.usable < need - 0.01}
        dim = self.palette().text().color()
        dim.setAlpha(110)
        # Stable sort: fits before too short, placed before not, otherwise project order.
        for e in sorted(shown, key=lambda e: (e.path in short, not e.placed)):
            item = QListWidgetItem(f"{_P(e.path).name}\n{e.info}" + (f" · used {e.used}×" if e.used else ""))
            item.setData(Qt.UserRole, e.path)
            item.setData(Qt.UserRole + 2, e.placed)
            placed_note = f"\nPlaced in {e.placed} slot{'s' if e.placed != 1 else ''}" if e.placed else ""
            item.setToolTip(e.path + placed_note)
            if e.placed:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            if e.path in thumbs:
                item.setIcon(QIcon(thumbs[e.path]))
            if e.path in short:
                item.setForeground(dim)
                item.setData(Qt.UserRole + 1, True)
                if e.path in thumbs:  # a faded thumbnail too
                    item.setIcon(QIcon(QIcon(thumbs[e.path]).pixmap(self.iconSize(), QIcon.Disabled)))
                item.setToolTip(f"{e.path}{placed_note}\nToo short: {e.usable:.1f}s usable, this needs {need:.1f}s")
            self.addItem(item)
            item.setSelected(e.path in selected)


@dataclass
class BinEntry:
    path: str            # absolute
    info: str            # second line of the label
    used: int = 0        # times used on the timeline (including slots the sequencer filled)
    usable: float | None = None  # seconds between the clip's trim points (None: unknown)
    shape: str | None = None     # "vertical" / "square" / "horizontal" as displayed (None: unreadable)
    placed: int = 0      # slots of the project's own shots that name this clip (the user put it there)


SHAPE_FILTERS = [("All clips", "all"), ("Vertical", "vertical"), ("Square", "square"), ("Horizontal", "horizontal")]


class TimelineEditor(QWidget):
    """The Timeline tab. `base()` returns the project being edited (mutable), `current()` returns
    a resolved copy that includes the other tabs' settings."""

    def __init__(self, registry: Registry, base: Callable[[], Project], current: Callable[[], Project],
                 add_clips: Callable[[list[str]], None] | None = None,
                 remove_clips: Callable[[list[str]], None] | None = None,
                 mark_beats: Callable[[str], object] | None = None) -> None:
        super().__init__()
        self.registry, self.base, self.current = registry, base, current
        self.mark_beats_cb = mark_beats or (lambda path: None)
        self.add_clips_cb = add_clips or (lambda paths: None)
        self.remove_clips_cb = remove_clips or (lambda paths: None)
        self.thumbs: dict[str, QPixmap] = {}
        self.loader = ThumbLoader()
        self.loader.ready.connect(self._thumb_ready)
        self.history = edit.History()
        self.analysis: Analysis | None = None
        self.tl: Timeline | None = None
        self._taps: list[float] = []
        self._tap_section: int | None = None

        self.canvas = TimelineCanvas(registry)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.canvas)
        self.scroll.setWidgetResizable(False)
        self.scroll.setFixedHeight(HEIGHT + 24)
        self.inspector = Inspector(registry)

        bar = QHBoxLayout()
        self.play_btn = QToolButton(text="▶ Play")
        self.play_btn.setToolTip("Play / pause (Space)")
        add_btn = QToolButton(text="+ Section at playhead")
        add_btn.setToolTip("Split the section under the playhead (S)")
        self.tap_btn = QToolButton(text="Tap tempo")
        self.tap_btn.setToolTip("While playing, tap T on the beat (4+ taps) to set the section's tempo")
        zoom_in, zoom_out = QToolButton(text="Zoom +"), QToolButton(text="Zoom −")
        undo, redo = QToolButton(text="Undo"), QToolButton(text="Redo")
        refresh = QToolButton(text="Re-detect beats")
        self.grid_box = QComboBox()
        for n in SUBDIVISIONS:
            self.grid_box.addItem(f"Grid: {SUBDIVISION_NAMES[n]}", n)
        self.grid_box.setToolTip("Divide each beat into halves, thirds or quarters: the grid lines in the beat "
                                 "lane, where right-click splits land, the step of a shot's length, and where "
                                 "dragged section boundaries snap (hold Alt to drag freely).")
        self.status = QLabel()
        for wdg in (self.play_btn, add_btn, self.tap_btn, zoom_in, zoom_out, undo, redo, refresh, self.grid_box):
            bar.addWidget(wdg)
        bar.addStretch(1)
        bar.addWidget(self.status)

        right = QSplitter(Qt.Horizontal)
        top = QWidget()
        tl_lay = QVBoxLayout(top)
        tl_lay.setContentsMargins(0, 0, 0, 0)
        tl_lay.addWidget(self.scroll)
        legend = QLabel("Dashed shots are generated from the section's rules; solid ones are pinned. "
                        "Orange ticks are cuts, diamonds are transitions. Ctrl+wheel zooms.")
        legend.setWordWrap(True)
        tl_lay.addWidget(legend)
        bin_bar = QHBoxLayout()
        bin_bar.addWidget(QLabel("<b>Clips</b> (drag onto a shot; vertical clips suit the columns of a triptych; "
                                 "double-click to mark beats)"))
        bin_bar.addStretch(1)
        add_clips = QPushButton("Add clips…")
        rm_clips = QPushButton("Remove")
        fill = QPushButton("Fill empty slots")
        fill.setToolTip("Put footage into every slot that has none, matching vertical clips to tall slots and "
                        "widescreen clips to wide ones. This pins every shot.")
        self.footage_box = QCheckBox("Show footage")
        self.footage_box.setToolTip("Show the clips the final render would use, here and in the animatic")
        self.shape_filter = QComboBox()
        for text, value in SHAPE_FILTERS:
            self.shape_filter.addItem(text, value)
        self.shape_filter.setToolTip("Show only clips of one shape (as displayed). Square means within 5% of 1:1; "
                                     "vertical is taller than that, horizontal wider.")
        for wdg in (self.shape_filter, add_clips, rm_clips, fill, self.footage_box):
            bin_bar.addWidget(wdg)
        tl_lay.addLayout(bin_bar)
        self.bin = ClipBin()
        tl_lay.addWidget(self.bin, 1)
        add_clips.clicked.connect(self._browse_clips)
        rm_clips.clicked.connect(lambda: self._remove_selected_clips())
        fill.clicked.connect(self.fill_empty_slots)
        self.bin.itemDoubleClicked.connect(lambda it: self.mark_beats_cb(it.data(Qt.UserRole)))
        self.footage_box.toggled.connect(self._toggle_footage)
        self.shape_filter.currentIndexChanged.connect(lambda _i: self._show_bin())
        self._bin_entries: list[BinEntry] = []
        right.addWidget(top)
        inspector_scroll = QScrollArea()
        inspector_scroll.setWidget(self.inspector)
        inspector_scroll.setWidgetResizable(True)
        inspector_scroll.setMinimumWidth(320)
        right.addWidget(inspector_scroll)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 1)

        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addWidget(right, 1)

        self.canvas.seek.connect(self.seek)
        self.canvas.shot_selected.connect(self.select_shot)
        self.canvas.section_selected.connect(self.select_section)
        self.canvas.boundary_dragged.connect(self._drag_boundary)
        self.canvas.context_requested.connect(self._context)
        self.canvas.clips_dropped.connect(self.assign_clips)
        self.canvas.thumbs = self.thumbs
        self.inspector.changed.connect(self._apply_inspector)
        self.play_btn.clicked.connect(self.toggle_play)
        add_btn.clicked.connect(lambda: self.add_section(self.canvas.playhead))
        self.tap_btn.clicked.connect(self.tap)
        zoom_in.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.pps * 1.5))
        zoom_out.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.pps / 1.5))
        undo.clicked.connect(self.undo)
        redo.clicked.connect(self.redo)
        refresh.clicked.connect(lambda: self.reload(force=True))
        self.grid_box.currentIndexChanged.connect(self._grid_changed)
        for key, fn in (("Space", self.toggle_play), ("T", self.tap), ("S", lambda: self.add_section(self.canvas.playhead)),
                        (QKeySequence.Undo, self.undo), (QKeySequence.Redo, self.redo),
                        (QKeySequence.Delete, lambda: self.remove_shot())):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
        self.canvas.wheelEvent = self._wheel

        self.player = None
        if QMediaPlayer is not None:
            try:
                self.player = QMediaPlayer(self)
                self._audio_out = QAudioOutput(self)
                self.player.setAudioOutput(self._audio_out)
                self.player.mediaStatusChanged.connect(self._media_status)
            except Exception as exc:  # pragma: no cover
                log.warning("Audio playback unavailable: %s", exc)
                self.player = None
        self.play_btn.setEnabled(self.player is not None)
        self._timer = QTimer(self, interval=33, timeout=self._tick)
        self._loaded_media: str | None = None
        self._pending_seek: int | None = None
        self._media_offset: float | None = None
        self._built_from: str | None = None  # _state_key of the project self.tl was built from
        self._mix_dir: tempfile.TemporaryDirectory | None = None

    # ------------------------------------------------------------ data
    def _audio_key(self, p: Project) -> tuple | None:
        if not p.audio.path:
            return None
        path = p.resolve(p.audio.path)
        if not path.exists():
            return None
        return (str(path), p.audio.start, p.audio.end, p.beats.detector, repr(sorted(p.beats.options.items())))

    def reload(self, force: bool = False) -> None:
        """Re-analyse the song if it changed, then re-resolve and redraw."""
        p = self.current()
        key = self._audio_key(p)
        if key is None:
            self.analysis, self.tl = None, None
            self.canvas.message = "Choose a song on the first tab to start."
            self.canvas.set_data(None, None)
            return
        if not force and self.analysis is not None and self.analysis.key == key and self.tl is not None \
                and self._built_from == self._state_key(p):
            return  # nothing changed since the timeline was last built (e.g. switching tabs back and forth)
        if force or self.analysis is None or self.analysis.key != key:
            from PySide6.QtWidgets import QApplication
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                path, start, duration = audio_window(p)
                samples = decode_audio(path, ANALYSIS_SR, start, duration)
                detector = self.registry.create("beat_detectors", p.beats.detector, **p.beats.options)
                beats = np.asarray(detector.detect(samples, ANALYSIS_SR), dtype=float)
                beats = np.sort(beats[(beats >= 0) & (beats <= duration)])
                hop = ANALYSIS_SR // 100
                n = len(samples) // hop
                peaks = np.abs(samples[: n * hop]).reshape(n, hop).max(axis=1) if n else np.zeros(1)
                self.analysis = Analysis(key, beats, duration, peaks)
                if self.canvas.pps == 40.0 and self.scroll.viewport().width() > 100:
                    self.canvas.pps = max(4.0, (self.scroll.viewport().width() - 60) / duration)
            except Exception as exc:
                self.analysis, self.tl = None, None
                self.canvas.message = f"Could not analyse the song: {exc}"
                self.canvas.set_data(None, None)
                return
            finally:
                QApplication.restoreOverrideCursor()
        self.refresh()

    @staticmethod
    def _state_key(p: Project) -> str:
        """Everything the built timeline (and clip bin) depends on, apart from the song analysis."""
        def stamp(path) -> str:
            try:
                return file_key(p.resolve(path))
            except OSError:
                return "missing"
        try:  # file stamps too, so replacing a clip on disk (same name) is picked up
            return repr((str(p.base_dir), project_to_dict(p), [stamp(c.path) for c in p.clips]))
        except Exception:
            return ""  # unserialisable mid-edit state: always rebuild

    def refresh(self) -> None:
        if self.analysis is None:
            self.reload()
            return
        current = self.current()
        self._built_from = None
        self.footage_box.blockSignals(True)
        self.footage_box.setChecked(current.animatic.use_clips)
        self.footage_box.blockSignals(False)
        self.grid_box.blockSignals(True)
        self.grid_box.setCurrentIndex(max(0, self.grid_box.findData(current.beats.subdivision)))
        self.grid_box.blockSignals(False)
        self.canvas.subdivision = current.beats.subdivision
        try:
            self.tl = build_timeline(current, self.analysis.beats, self.analysis.duration,
                                     self.registry, footage=current.animatic.use_clips)
        except Exception as exc:
            self.status.setText(f"⚠ {exc}")
            return
        self._populate_bin(current)
        self._built_from = self._state_key(current) or None
        n_pinned = sum(1 for s in self.tl.shots if s.spec_index is not None)
        self.status.setText(f"{len(self.tl.sections)} sections, {len(self.tl.shots)} shots ({n_pinned} pinned)")
        self.canvas.set_data(self.tl, self.analysis)
        # Keep the inspector in sync with what's selected.
        if self.canvas.selected_shot is not None and self.canvas.selected_shot < len(self.tl.shots):
            self.inspector.show_shot(self.base(), self.tl, self.canvas.selected_shot)
        elif self.canvas.selected_section is not None and self.canvas.selected_section < len(self.tl.sections):
            self.inspector.show_section(self.base(), self.tl, self.canvas.selected_section)

    def apply(self, fn: Callable[[Project, Timeline], None]) -> bool:
        """Run one edit against the live project, with undo, then refresh. Returns success."""
        if self.tl is None:
            return False
        project = self.base()
        self.history.record(project)
        try:
            edit.ensure_sections(project)
            fn(project, self.tl)
        except ValueError as exc:
            self.history.undo(project)
            self.status.setText(f"⚠ {exc}")
            return False
        self.refresh()
        return True

    # ------------------------------------------------------------ actions
    def select_shot(self, k: int, slot: int | None = None) -> None:
        if slot is not None:
            self.canvas.selected_slot = slot
        self.canvas.selected_shot, self.canvas.selected_section = k, None
        self.canvas.update()
        self._show_bin()
        edit.ensure_sections(self.base())
        self.inspector.show_shot(self.base(), self.tl, k)

    def select_section(self, i: int) -> None:
        self.canvas.selected_section, self.canvas.selected_shot, self.canvas.selected_slot = i, None, None
        self.canvas.update()
        self._show_bin()
        edit.ensure_sections(self.base())
        self.inspector.show_section(self.base(), self.tl, i)

    def add_section(self, at: float) -> None:
        if self.apply(lambda p, tl: edit.add_section(p, tl, at)):
            self.select_section(edit.section_at(self.tl, at))

    def remove_section(self, i: int) -> None:
        idx = self.tl.sections[i].spec_index
        if self.apply(lambda p, tl: edit.remove_section(p, idx)):
            self.inspector.clear()
            self.canvas.selected_section = None

    def rename_section(self, i: int) -> None:
        spec_i = self.tl.sections[i].spec_index
        name, ok = QInputDialog.getText(self, "Rename section", "Name", text=self.tl.sections[i].name)
        if ok and name.strip():
            self.apply(lambda p, tl: setattr(p.sections[spec_i], "name", name.strip()))

    def _drag_boundary(self, i: int, t: float, finished: bool) -> None:
        spec_i = self.tl.sections[i].spec_index
        project = self.base()
        if not getattr(self, "_dragging", False):
            self.history.record(project)
            self._dragging = True
        from PySide6.QtWidgets import QApplication
        if not QApplication.keyboardModifiers() & Qt.AltModifier:
            t = self.snap(t)
        edit.move_section_start(project, spec_i, t, self.tl.duration)
        self.refresh()
        if finished:
            self._dragging = False

    def _grid_changed(self, _i: int) -> None:
        self.base().beats.subdivision = int(self.grid_box.currentData())
        self.refresh()

    def snap(self, t: float) -> float:
        """t moved to the nearest grid point (per the toolbar grid) if one is within 10 px."""
        if self.tl is None:
            return t
        sub = self.base().beats.subdivision
        ticks = np.concatenate([sec.grid.ticks(sub) for sec in self.tl.sections] or [np.array([])])
        if not len(ticks):
            return t
        near = float(ticks[np.argmin(np.abs(ticks - t))])
        return near if abs(near - t) * self.canvas.pps <= 10 else t

    def _apply_inspector(self, fn, _needs_pin) -> None:
        self.apply(fn)

    def _context(self, lane: str, t: float, pos) -> None:
        if lane == "rename":
            self.rename_section(edit.section_at(self.tl, t))
            return
        self.context_menu(lane, t).exec(pos)

    def context_menu(self, lane: str, t: float) -> QMenu:
        """The right-click menu for a lane at time t (the shots lane also uses canvas.context_slot)."""
        i = edit.section_at(self.tl, t)
        menu = QMenu(self)
        if lane in ("sections", "ruler", "wave", "beats"):
            menu.addAction(f"Add section at {_fmt_time(t)}", lambda: self.add_section(t))
            menu.addAction(f"Rename '{self.tl.sections[i].name}'…", lambda: self.rename_section(i))
            act = menu.addAction(f"Delete '{self.tl.sections[i].name}'", lambda: self.remove_section(i))
            act.setEnabled(len(self.tl.sections) > 1)
        elif lane == "shots":
            k = edit.shot_at(self.tl, t)
            shot = self.tl.shots[k]
            at = None
            try:
                at, kind = edit.split_point(self.base(), self.tl, k, t)
                split = menu.addAction(f"Split shot at {'downbeat' if kind == 'downbeat' else 'beat'} "
                                       f"{_fmt_time(at)}", lambda: self.split_shot(k, t))
            except ValueError:
                split = menu.addAction("Split shot (no beat inside it)")
                split.setEnabled(False)
            sub = self.base().beats.subdivision
            try:  # also offer the nearest point of the grid when it isn't the same place
                g_at, g_kind = edit.split_point(self.base(), self.tl, k, t, snap=sub)
                if at is None or abs(g_at - at) > 1e-3:
                    menu.addAction(f"Split shot at nearest {g_kind} {_fmt_time(g_at)}",
                                   lambda: self.split_shot(k, t, snap=sub))
            except ValueError:
                pass
            in_section = sum(1 for x in self.tl.shots if x.section == shot.section)
            first = k == 0 or self.tl.shots[k - 1].section != shot.section
            rm = menu.addAction("Remove shot (the next one takes its time)" if first else
                                "Remove shot (the previous one takes its time)", lambda: self.remove_shot(k))
            if in_section < 2:
                rm.setText("Remove shot (the only one in its section)")
                rm.setEnabled(False)
            self._add_clear_actions(menu, k)
            menu.addSeparator()
            menu.addAction("Pin this shot", lambda: self.apply(lambda p, tl: edit.pin_shot(p, tl, k)))
            if shot.spec_index is not None:
                si = self.tl.sections[shot.section].spec_index
                menu.addAction("Unpin from here", lambda: self.apply(
                    lambda p, tl: edit.unpin_shots_from(p, si, shot.spec_index)))
        return menu

    def split_shot(self, k: int, at: float, snap: int | None = None) -> None:
        """Split shot k at the downbeat nearest `at` (the nearest beat if it holds no downbeat), or with
        `snap`, at the nearest point of that grid (1 = beat, 2 = half beat, 4 = quarter beat)."""
        result: list = []
        if self.apply(lambda p, tl: result.append(edit.split_shot(p, tl, k, at, snap))):
            t, kind = result[0]
            self.select_shot(edit.shot_at(self.tl, t))
            note = (f" (on the {kind} grid)" if snap else
                    "" if kind == "downbeat" else " (no downbeat inside the shot, so on the nearest beat)")
            self.status.setText(f"Split at {_fmt_time(t)}{note}")

    def remove_shot(self, k: int | None = None) -> None:
        """Delete shot k (default: the selected one); its neighbour in the section takes its time."""
        k = self.canvas.selected_shot if k is None else k
        if self.tl is None or k is None or k >= len(self.tl.shots):
            return
        result: list[int] = []
        if self.apply(lambda p, tl: result.append(edit.remove_shot(p, tl, k))):
            self.select_shot(result[0])
            self.status.setText("Shot removed")

    def clear_slot(self, k: int, j: int | None) -> None:
        if self.apply(lambda p, tl: edit.clear_slot(p, tl, k, j)):
            self.select_shot(k)

    def _add_clear_actions(self, menu: QMenu, k: int) -> None:
        """'Remove clip' for the slot under the cursor, every other slot holding one, and all at once."""
        shot = self.tl.shots[k]
        spec = None
        if shot.spec_index is not None:
            spec = self.base().sections[self.tl.sections[shot.section].spec_index].shots[shot.spec_index]
        # Only clips the user put there (or a slot set to continue one) can be removed; generated footage
        # is the sequencer's pick and comes back on its own.
        assigned = [j for j in range(len(shot.slots))
                    if spec and j < len(spec.slots) and (spec.slots[j].clip or spec.slots[j].follow)]
        hit = self.canvas.context_slot
        under = hit[1] if hit and hit[0] == k else None
        if not assigned:
            act = menu.addAction("Remove clip (none assigned)")
            act.setEnabled(False)
            return
        order = ([under] if under in assigned else []) + [j for j in assigned if j != under]
        for j in order:
            sl = shot.slots[j]
            what = sl.clip.name if sl.clip is not None else (sl.label or "clip")
            where = f" from '{sl.name}'" if len(shot.slots) > 1 else ""
            menu.addAction(f"Remove {what}{where}", lambda j=j: self.clear_slot(k, j))
        if len(assigned) > 1:
            menu.addAction("Remove all clips from this shot", lambda: self.clear_slot(k, None))

    def undo(self) -> None:
        if self.history.undo(self.base()):
            self.refresh()

    def redo(self) -> None:
        if self.history.redo(self.base()):
            self.refresh()

    def _wheel(self, e) -> None:
        if e.modifiers() & Qt.ControlModifier:
            t = self.canvas.t(e.position().x())
            self.canvas.set_zoom(self.canvas.pps * (1.25 if e.angleDelta().y() > 0 else 0.8))
            self.scroll.horizontalScrollBar().setValue(int(self.canvas.x(t) - e.position().x()
                                                           + self.scroll.horizontalScrollBar().value()))
        else:
            bar = self.scroll.horizontalScrollBar()
            bar.setValue(bar.value() - e.angleDelta().y())

    # ------------------------------------------------------------ clips
    def _populate_bin(self, project: Project) -> None:
        used: dict[str, int] = {}
        for shot in self.tl.shots:
            for slot in shot.slots:
                if slot.clip is not None:
                    used[str(slot.clip)] = used.get(str(slot.clip), 0) + 1
        placed: dict[str, int] = {}
        for section in project.sections:
            for shot_spec in section.shots:
                for spec in shot_spec.slots:
                    if spec.clip and not spec.follow:
                        key = str(project.resolve(spec.clip))
                        placed[key] = placed.get(key, 0) + 1
        entries = []
        for c in project.clips:
            path = str(project.resolve(c.path))
            usable = shape = None
            try:
                info = probe(path)
                text = f"{info.duration or 0:.1f}s · {info.orientation or '?'}"
                if c.beats:
                    text += f" · ♪{len(c.beats)}"
                if info.duration is not None:
                    end = min(c.end, info.duration) if c.end is not None else info.duration
                    usable = max(0.0, end - c.start)
                shape = info.orientation
                self.loader.request(path)
            except Exception:
                text = "missing"
            entries.append(BinEntry(path, text, used.get(path, 0), usable, shape, placed.get(path, 0)))
        self._bin_entries = entries
        self._show_bin()

    def _bin_need(self) -> float | None:
        """Footage the selected shot (or the clicked slot of it) needs, or None when no shot is selected."""
        k = self.canvas.selected_shot
        if self.tl is None or k is None or k >= len(self.tl.shots):
            return None
        j = self.canvas.selected_slot
        return edit.footage_needed(self.tl, k, j if j is not None and j < len(self.tl.shots[k].slots) else None)

    def _show_bin(self) -> None:
        self.bin.populate(self._bin_entries, self.thumbs, self._bin_need(), self.shape_filter.currentData())

    def _thumb_ready(self, path: str, image: str) -> None:
        self.thumbs[path] = QPixmap(image)
        for i in range(self.bin.count()):
            item = self.bin.item(i)
            if item.data(Qt.UserRole) == path:
                item.setIcon(QIcon(self.thumbs[path]))
        self.canvas.update()

    def _browse_clips(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        from ezmvm.gui.app import VIDEO_FILTER
        paths, _ = QFileDialog.getOpenFileNames(self, "Add clips", str(self.base().base_dir), VIDEO_FILTER)
        if paths:
            self.add_clips_cb(paths)
            self.refresh()

    def _remove_selected_clips(self) -> None:
        paths = [it.data(Qt.UserRole) for it in self.bin.selectedItems()]
        if paths:
            self.remove_clips_cb(paths)
            self.refresh()

    def assign_clips(self, shot_index: int, slot_index: int, paths: list[str]) -> None:
        """Drop handler: clips onto a shot's slot (new files are added to the clip list too)."""
        known = {str(self.current().resolve(c.path)) for c in self.current().clips}
        new = [p for p in paths if str(self.current().resolve(p)) not in known]
        if new:
            self.add_clips_cb(new)
        if self.apply(lambda p, tl: edit.assign_clips(p, tl, shot_index, slot_index, paths)):
            self.select_shot(shot_index, slot_index)

    def fill_empty_slots(self) -> None:
        current = self.current()
        if not current.clips:
            self.status.setText("⚠ Add some clips first")
            return
        try:
            footage_tl = build_timeline(current, self.analysis.beats, self.analysis.duration, self.registry,
                                        footage=True)
        except Exception as exc:
            self.status.setText(f"⚠ {exc}")
            return
        count = []
        self.apply(lambda p, tl: count.append(edit.autofill(p, footage_tl)))
        if count:
            self.status.setText(f"Filled {count[0]} slots")

    def _toggle_footage(self, on: bool) -> None:
        self.base().animatic.use_clips = on
        self.refresh()

    # ------------------------------------------------------------ playback & tap tempo
    def seek(self, t: float) -> None:
        self.canvas.playhead = t
        self.canvas.update()
        if self.player is not None and self._loaded_media:
            self.player.setPosition(int((self._audio_start() + t) * 1000))

    def _audio_start(self) -> float:
        """Where output time 0 is in the file being played (the song's trim, or 0 for a preview mix)."""
        if self._media_offset is not None:
            return self._media_offset
        return max(0.0, self.current().audio.start)

    def _playback_source(self) -> tuple[str, float]:
        """The file to play and its offset: the song, or a mix with clip sound when any slot asks for it."""
        song = self.analysis.key[0]
        p = self.current()
        if not any(sl.audio for sec in p.sections for sh in sec.shots for sl in sh.slots):
            return song, max(0.0, p.audio.start)
        try:
            tl = self.tl
            if not p.animatic.use_clips:  # generated slots only get footage (and its sound) when resolved with it
                tl = build_timeline(p, self.analysis.beats, self.analysis.duration, self.registry, footage=True)
            sounds = clip_sounds(tl)
            if not sounds:
                return song, max(0.0, p.audio.start)
            key = repr((song, p.audio.start, p.audio.end, p.audio.fade_out, p.audio.duck,
                        [tuple(vars(x).values()) for x in sounds]))
            name = f"preview_{hashlib.sha1(key.encode()).hexdigest()[:16]}.wav"
            if self._mix_dir is None:
                self._mix_dir = tempfile.TemporaryDirectory(prefix="ezmvm-preview-")
            out = Path(self._mix_dir.name) / name
            if not out.exists():
                from PySide6.QtWidgets import QApplication
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    for old in Path(self._mix_dir.name).glob("preview_*"):
                        old.unlink(missing_ok=True)
                    preview_mix(p, tl, out)
                finally:
                    QApplication.restoreOverrideCursor()
            return str(out), 0.0
        except Exception as exc:
            log.warning("Could not mix clip sound for playback: %s", exc)
            self.status.setText(f"⚠ Playing the song only: {exc}")
            return song, max(0.0, p.audio.start)

    def toggle_play(self) -> None:
        if self.player is None or self.tl is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            self._timer.stop()
            self.play_btn.setText("▶ Play")
            return
        path, self._media_offset = self._playback_source()
        pos = int((self._media_offset + self.canvas.playhead) * 1000)
        if self._loaded_media != path:
            self.player.setSource(QUrl.fromLocalFile(path))
            self._loaded_media = path
            self._pending_seek = pos  # seeking before the media has loaded is ignored
        self.player.setPosition(pos)
        self.player.play()
        self._timer.start()
        self.play_btn.setText("❚❚ Pause")

    def _media_status(self, status) -> None:
        if self._pending_seek is not None and status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            self.player.setPosition(self._pending_seek)
            self._pending_seek = None

    def _tick(self) -> None:
        t = self.player.position() / 1000 - self._audio_start()
        if self.tl and t >= self.tl.duration:
            self.toggle_play()
            return
        self.canvas.playhead = max(0.0, t)
        self.canvas.update()
        x = self.canvas.x(self.canvas.playhead)
        bar = self.scroll.horizontalScrollBar()
        view = self.scroll.viewport().width()
        if not bar.value() + 40 < x < bar.value() + view - 40:
            bar.setValue(int(x - 80))

    def tap(self) -> None:
        if self.tl is None:
            return
        t = self.canvas.playhead
        if self._taps and (t - self._taps[-1] > 2.0 or t < self._taps[-1]):
            self._taps = []
        if not self._taps:
            self._tap_section = edit.section_at(self.tl, t)
        self._taps.append(t)
        result = edit.tap_tempo(self._taps)
        if result is None:
            self.status.setText(f"Tap {len(self._taps)}… keep tapping on the beat")
            return
        bpm, beat = result
        spec_i = self.tl.sections[self._tap_section].spec_index
        project = self.base()
        if len(self._taps) == 4:
            self.history.record(project)
        edit.ensure_sections(project)
        project.sections[spec_i].bpm, project.sections[spec_i].first_beat = bpm, beat
        self.refresh()
        self.status.setText(f"Tapped {bpm:.1f} BPM into '{project.sections[spec_i].name}'")

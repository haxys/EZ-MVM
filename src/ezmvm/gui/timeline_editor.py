"""Timeline editor: see and shape the choreography of a video against its song.

Lanes, top to bottom: time ruler, sections, waveform, beat grid, shots (with transitions between
them). The editor never owns the project: it reads the live project from the main window, changes
it only through `ezmvm.edit`, and re-resolves the timeline after every edit.
"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from functools import partial
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np
from PySide6.QtCore import QMimeData, QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QIcon, QKeySequence, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ezmvm.storage import project_to_dict
from ezmvm import edit
from ezmvm.app import SHAPE_FILTERS, PreviewAudio, clock, shot_summary, slot_notes, VARIETY_LABELS, WILD_CARD_LABEL, BinEntry, bin_entries, bin_rows, selection_clips, \
    selection_panel_shape, drop_misfits
from ezmvm.choreography import ENERGY_LEVELS, Project, SectionVariety, SlotSpec
from ezmvm.grid import SUBDIVISION_NAMES, SUBDIVISIONS, TIME_SIGNATURES, parse_meter, tidy
from ezmvm.gui.effects_editor import EffectsEditor
from ezmvm.gui.widgets import VIDEO_FILTER, CollapsibleBox, FilePicker, FlowLayout
from ezmvm.media import ProbeCatalog, cache_dir, file_key, probe, thumbnail
from ezmvm.playback import BAR, BEAT, EIGHTH, PlayStart, step_from
from ezmvm.plugins import Registry
from ezmvm.presets import apply_preset_to_group, apply_presets, builtin_presets
from ezmvm.song import SongAnalysis, analyse_song, song_key, suggest_song_sections
from ezmvm.timeline import Timeline, build_timeline
from ezmvm.timeline.beat_grid import DETECTED, STEADY, song_tempo
from ezmvm.timeline.key_beats import SAME as KEY_SAME, key_beats, resolve_keys
from ezmvm.timeline.model import Slot

log = logging.getLogger(__name__)

try:  # Playback is optional: the editor works without a multimedia backend.
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    HAS_PLAYBACK = True
except Exception:  # pragma: no cover
    HAS_PLAYBACK = False

RULER, SECTIONS, WAVE, BEATS, SHOTS = 22, 30, 56, 16, 86
LANE_Y = {"ruler": 0, "sections": RULER, "wave": RULER + SECTIONS, "beats": RULER + SECTIONS + WAVE,
          "shots": RULER + SECTIONS + WAVE + BEATS}
HEIGHT = RULER + SECTIONS + WAVE + BEATS + SHOTS + 8
HANDLE = 5  # px either side of a section boundary that grabs it
KEY_NUDGE = 0.01  # seconds a key beat moves per [ or ]
CLIP_MARK = QColor(255, 190, 0)  # amber: panels showing a clip selected in the clip bin
INVALID = QColor(220, 30, 30)    # red: a panel showing a clip it can't take (a vertical clip in a wide panel)


_fmt_time = clock


class TimelineCanvas(QWidget):
    seek = Signal(float)
    shot_selected = Signal(int)
    section_selected = Signal(int)
    boundary_dragged = Signal(int, float, bool)  # timeline section index, time, finished
    context_requested = Signal(str, float, object)  # lane, time, global QPoint
    clips_dropped = Signal(int, int, list)  # shot index, slot index, file paths
    wheeled = Signal(object)  # the QWheelEvent: the editor zooms or scrolls the view
    stepped = Signal(int, str)  # arrow key: direction (+1/-1), step (playback.BEAT / EIGHTH / BAR)
    key_dragged = Signal(int, float, bool)  # key beat index, time, finished

    def __init__(self, registry: Registry) -> None:
        super().__init__()
        self.registry = registry
        self.tl: Timeline | None = None
        self.analysis: SongAnalysis | None = None
        self.pps = 40.0  # pixels per second
        self.playhead = 0.0
        self.play_start = PlayStart()  # where Play begins: the last click, not the last pause
        self.selected_shot: int | None = None
        self.selected_slot: int | None = None     # the panel clicked in the selected shot
        self.selected_section: int | None = None
        self.context_slot: tuple[int, int] | None = None  # (shot, slot) under the last right-click
        self.message = "Choose a song on the first tab to start."
        self.subdivision = 1  # grid lines drawn between beats (1 = none, 2 = halves, 4 = quarters)
        self._drag: int | None = None
        self.key_beats: list[float] = []  # where the beat grid is lined up (the first is beat 1 of bar 1)
        self._key_drag: int | None = None
        self.thumbs: dict[str, QPixmap] = {}   # clip path -> thumbnail, filled by the editor
        self.marked_clips: set[str] = set()    # clips selected in the clip bin: their panels are outlined
        self.drop_target: tuple[int, int] | None = None
        self.drop_invalid = False  # the clips being dragged can't fill the panel under the cursor
        # (shot, slot, paths) -> the dropped clips that panel can't take; set by the editor
        self.drop_misfits: Callable[[int, int, list[str]], list[str]] | None = None
        self.setAcceptDrops(True)
        self.setMinimumHeight(HEIGHT)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    # ------------------------------------------------------------ geometry
    @property
    def _shown(self) -> Timeline:
        """The timeline being drawn (only asked for while there is one)."""
        assert self.tl is not None
        return self.tl

    def x_at(self, t: float) -> float:
        return 8 + t * self.pps

    def t_at(self, x: float) -> float:
        return max(0.0, (x - 8) / self.pps)

    def set_data(self, tl: Timeline | None, analysis: SongAnalysis | None) -> None:
        self.tl, self.analysis = tl, analysis
        duration = tl.duration if tl else 0
        self.setFixedSize(int(self.x_at(duration) + 40), HEIGHT)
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
            if abs(self.x_at(sec.start) - x) <= HANDLE:
                return i
        return None

    def key_near(self, x: float) -> int | None:
        """Index of the key beat flag under x, if any."""
        for i, k in enumerate(self.key_beats):
            if abs(self.x_at(k) - x) <= HANDLE + 1:
                return i
        return None

    # ------------------------------------------------------------ painting
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        p.fillRect(self.rect(), pal.base())
        if not self.tl:
            p.setPen(pal.text().color())
            p.drawText(self.rect().adjusted(16, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.message)
            return
        self._paint_ruler(p)
        self._paint_sections(p)
        self._paint_wave(p)
        self._paint_beats(p)
        self._paint_shots(p)
        self._paint_key_beats(p)
        self._paint_play_start(p)
        x = self.x_at(self.playhead)
        p.setPen(QPen(QColor("#e53935"), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, HEIGHT))

    def _paint_play_start(self, p: QPainter) -> None:
        """The play-start marker: a flag on the ruler and a dashed line where Play begins."""
        x = self.x_at(self.play_start.at)
        colour = QColor("#43a047")
        p.setPen(QPen(colour, 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(x, 0), QPointF(x, HEIGHT))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        p.drawPolygon(QPolygonF([QPointF(x, 0), QPointF(x + 9, 5), QPointF(x, 10)]))
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_key_beats(self, p: QPainter) -> None:
        """Key beats: a purple line through the wave and beat lanes and a flag on the ruler ("1" on the first
        beat), which can be dragged to nudge it."""
        colour = QColor("#8e24aa")
        p.setFont(QFont(self.font().family(), 7, QFont.Weight.Bold))
        for i, k in enumerate(self.key_beats):
            x = self.x_at(k)
            p.setPen(QPen(colour, 2))
            p.drawLine(QPointF(x, LANE_Y["wave"]), QPointF(x, LANE_Y["shots"]))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawRect(QRectF(x - 6, RULER - 12, 12, 12))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(Qt.GlobalColor.white)
            p.drawText(QRectF(x - 6, RULER - 12, 12, 12), Qt.AlignmentFlag.AlignCenter, "1" if i == 0 else "K")

    def _paint_ruler(self, p: QPainter) -> None:
        text = self.palette().text().color()
        p.setPen(text)
        p.setFont(QFont(self.font().family(), 8))
        step = next(s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120) if s * self.pps >= 60)
        t = 0.0
        while t <= self._shown.duration:
            x = self.x_at(t)
            p.drawLine(QPointF(x, RULER - 6), QPointF(x, RULER))
            p.drawText(QPointF(x + 2, RULER - 8), _fmt_time(t))
            t += step

    def _paint_sections(self, p: QPainter) -> None:
        y = LANE_Y["sections"]
        p.setFont(QFont(self.font().family(), 9, QFont.Weight.Bold))
        for i, sec in enumerate(self._shown.sections):
            r = QRectF(self.x_at(sec.start), y + 2, (sec.end - sec.start) * self.pps, SECTIONS - 4)
            p.fillRect(r, QColor(sec.color))
            if i == self.selected_section:
                p.setPen(QPen(self.palette().highlight().color(), 3))
                p.drawRect(r.adjusted(1, 1, -1, -1))
            p.setPen(Qt.GlobalColor.white)
            bpm = f"  {sec.bpm:.0f} BPM" if sec.bpm else ""
            p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"{sec.name}{bpm}  {sec.meter}")
            if i > 0:  # drag handle
                p.fillRect(QRectF(r.left() - 2, y, 4, SECTIONS), QColor("white"))

    def _paint_wave(self, p: QPainter) -> None:
        a = self.analysis
        y0, h = LANE_Y["wave"], WAVE
        mid = y0 + h / 2
        p.setPen(QPen(self.palette().mid().color(), 1))
        p.drawLine(QPointF(self.x_at(0), mid), QPointF(self.x_at(self._shown.duration), mid))
        if a is None or not len(a.peaks):
            return
        scale = (h / 2 - 3) / max(1e-6, float(a.peaks.max()))
        color = self.palette().text().color()
        color.setAlpha(150)
        p.setPen(QPen(color, 1))
        bins_per_px = a.sr_peaks / self.pps
        for px in range(int(self.x_at(0)), int(self.x_at(a.duration))):
            t0 = self.t_at(px)
            i0 = int(t0 * a.sr_peaks)
            i1 = max(i0 + 1, int(i0 + bins_per_px))
            v = float(a.peaks[i0:i1].max()) * scale if i0 < len(a.peaks) else 0
            p.drawLine(QPointF(px, mid - v), QPointF(px, mid + v))

    def _paint_beats(self, p: QPainter) -> None:
        y0 = LANE_Y["beats"]
        color = self.palette().text().color()
        faint = QColor(color)
        faint.setAlpha(90)
        for sec in self._shown.sections:
            # Subdivisions: short faint ticks, only when zoomed in far enough to tell them apart.
            beats = np.asarray(sec.beats, dtype=float)
            if self.subdivision > 1 and len(beats) > 1 and np.median(np.diff(beats)) * self.pps / self.subdivision >= 5:
                p.setPen(QPen(faint, 1))
                for t in sec.grid.ticks(self.subdivision):
                    x = self.x_at(float(t))
                    p.drawLine(QPointF(x, y0 + BEATS / 2), QPointF(x, y0 + BEATS - 3))
            p.setPen(QPen(color, 1))
            for b in beats:
                x = self.x_at(float(b))
                p.drawLine(QPointF(x, y0 + 5), QPointF(x, y0 + BEATS - 3))
            # Downbeats (the first beat of each bar): full height, thicker, numbered when there's room.
            downs = np.asarray(sec.downbeats, dtype=float)
            numbered = len(downs) > 1 and np.median(np.diff(downs)) * self.pps >= 28
            p.setFont(QFont(self.font().family(), 7))
            for n, b in enumerate(downs, start=sec.first_bar):
                x = self.x_at(float(b))
                p.setPen(QPen(color, 2))
                p.drawLine(QPointF(x, y0 + 1), QPointF(x, y0 + BEATS - 1))
                if numbered:
                    p.setPen(color)
                    p.drawText(QPointF(x + 3, y0 + 8), str(n))
        cuts = {round(s.start, 3) for s in self._shown.shots}
        p.setPen(QPen(QColor("#e5a400"), 2))
        for c in cuts:
            x = self.x_at(c)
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
        p.setBrush(Qt.BrushStyle.NoBrush)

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
            if slot is not None and slot.misfit:
                self._paint_invalid(p, pr)
            if self.drop_target == (k, pn.slot):
                p.fillRect(pr, QColor(255, 80, 80, 150) if self.drop_invalid else QColor(255, 255, 255, 140))

    def _paint_invalid(self, p: QPainter, pr: QRectF) -> None:
        """Mark a panel whose clip can't fill it: red hatching, a red border and an X, like a wrong move."""
        p.save()
        p.setClipRect(pr)
        tint = QColor(INVALID)
        tint.setAlpha(90)
        p.fillRect(pr, tint)
        p.fillRect(pr, QBrush(INVALID, Qt.BrushStyle.BDiagPattern))
        p.setPen(QPen(INVALID, 2))
        p.drawRect(pr.adjusted(1, 1, -1, -1))
        if pr.width() > 14 and pr.height() > 14:
            text = "✕" if pr.width() < 70 else "✕ vertical"
            box = QRectF(p.fontMetrics().boundingRect(text)).adjusted(-4, -2, 4, 2)
            box.moveCenter(pr.center())
            p.fillRect(box, INVALID)
            p.setPen(Qt.GlobalColor.white)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()

    def _outline_marked(self, p: QPainter, shot, r: QRectF) -> None:
        """Outline the panels showing a clip selected in the bin, and a bar above the shot that stays
        visible however far the timeline is zoomed out."""
        p.fillRect(QRectF(r.left(), r.top() - 4, r.width(), 4), CLIP_MARK)
        p.setPen(QPen(CLIP_MARK, 3))
        for pn, pr in self._panel_rects(shot.layout, r):
            slot = shot.slots[pn.slot] if pn.slot < len(shot.slots) else None
            if slot and slot.clip and str(slot.clip) in self.marked_clips:
                p.drawRect(pr.adjusted(1.5, 1.5, -1.5, -1.5))

    def uses_marked_clip(self, shot) -> bool:
        return any(sl.clip is not None and str(sl.clip) in self.marked_clips for sl in shot.slots)

    def slot_at(self, x: float, y: float) -> tuple[int, int] | None:
        """(shot, slot) under a point in the shots lane, or None."""
        if not self.tl or self.lane_at(y) != "shots":
            return None
        k = edit.shot_at(self._shown, self.t_at(x))
        shot = self._shown.shots[k]
        r = QRectF(self.x_at(shot.start) + 1, LANE_Y["shots"] + 4, (shot.end - shot.start) * self.pps - 2, SHOTS - 30)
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
        self.drop_invalid = False
        if self.drop_target is not None and self.drop_misfits is not None:
            paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
            self.drop_invalid = bool(self.drop_misfits(self.drop_target[0], self.drop_target[1], paths))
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
        for k, shot in enumerate(self._shown.shots):
            r = QRectF(self.x_at(shot.start) + 1, y0, (shot.end - shot.start) * self.pps - 2, h)
            color = QColor(shot.slots[0].color if shot.slots else self._shown.sections[shot.section].color)
            p.fillRect(r, color)
            self._paint_panels(p, k, shot, r)
            pinned = shot.spec_index is not None
            pen = QPen(QColor("white") if pinned else QColor(255, 255, 255, 120), 2 if pinned else 1)
            if not pinned:
                pen.setStyle(Qt.PenStyle.DashLine)
            if k == self.selected_shot:
                pen = QPen(self.palette().highlight().color(), 3)
            p.setPen(pen)
            p.drawRect(r.adjusted(1, 1, -1, -1))
            if self.uses_marked_clip(shot):
                self._outline_marked(p, shot, r)
            if r.width() > 40:
                self._layout_icon(p, shot.layout, QRectF(r.left() + 5, r.top() + 5, 32, 18))
            if r.width() > 48 and shot.effects:
                fx = QRectF(r.right() - 40, r.top() + 4, 18, 16)  # this shot has effects
                p.fillRect(fx, QColor(0, 0, 0, 150))
                p.setPen(Qt.GlobalColor.white)
                p.drawText(fx, Qt.AlignmentFlag.AlignCenter, "fx")
            if r.width() > 24 and any(s.audio and s.clip for s in shot.slots):
                badge = QRectF(r.right() - 20, r.top() + 4, 16, 16)  # this shot plays clip sound
                p.fillRect(badge, QColor(0, 0, 0, 150))
                p.setPen(Qt.GlobalColor.white)
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, "♪")
            if r.width() > 50 and not any(s.clip and str(s.clip) in self.thumbs for s in shot.slots):
                p.setPen(Qt.GlobalColor.white)
                labels = " | ".join(s.clip.name if s.clip else s.label for s in shot.slots)
                p.drawText(r.adjusted(5, 26, -4, -2), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, labels)
        # Transitions: a band as long as the transition, a diamond on the cut, and its name.
        ty = y0 + h + 4
        metrics = p.fontMetrics()
        for k, shot in enumerate(self._shown.shots[:-1]):
            x = self.x_at(shot.end)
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
            room = self.x_at(self._shown.shots[k + 1].end) - x - 14 if k + 2 < len(self._shown.shots) else 200
            name = metrics.elidedText(shot.transition or "", Qt.TextElideMode.ElideRight, int(room))
            if room > 18:
                p.setPen(self.palette().text().color())
                p.drawText(QPointF(x + 7, ty + 9), name)

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e) -> None:
        if not self.tl:
            return
        pos = e.position()
        lane, t = self.lane_at(pos.y()), self.t_at(pos.x())
        if e.button() == Qt.MouseButton.RightButton:
            self.context_slot = self.slot_at(pos.x(), pos.y())
            self.context_requested.emit(lane, t, e.globalPosition().toPoint())
            return
        key = self.key_near(pos.x()) if lane in ("ruler", "beats") else None
        if key is not None:
            self._key_drag = key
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
            self.boundary_dragged.emit(self._drag, self.t_at(pos.x()), False)
            return
        if self._key_drag is not None:
            self.key_dragged.emit(self._key_drag, self.t_at(pos.x()), False)
            return
        lane = self.lane_at(pos.y())
        near = (lane == "sections" and self.boundary_near(pos.x()) is not None) or \
            (lane in ("ruler", "beats") and self.key_near(pos.x()) is not None)
        self.setCursor(Qt.CursorShape.SizeHorCursor if near else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, e) -> None:
        if self._drag is not None:
            self.boundary_dragged.emit(self._drag, self.t_at(e.position().x()), True)
            self._drag = None
        if self._key_drag is not None:
            self.key_dragged.emit(self._key_drag, self.t_at(e.position().x()), True)
            self._key_drag = None

    def mouseDoubleClickEvent(self, e) -> None:
        if self.tl and self.lane_at(e.position().y()) == "sections":
            self.context_requested.emit("rename", self.t_at(e.position().x()), None)

    def keyPressEvent(self, e) -> None:
        """Left/Right step the playhead a beat; Shift: an eighth of a beat; Ctrl (Cmd on a Mac): a bar."""
        direction = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: +1}.get(e.key())
        if direction is None or self.tl is None:
            super().keyPressEvent(e)
            return
        mods = e.modifiers()
        # Qt reports Cmd as Control on a Mac, and the Ctrl key as Meta: either means a bar.
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
            unit = BAR
        elif mods & Qt.KeyboardModifier.ShiftModifier:
            unit = EIGHTH
        else:
            unit = BEAT
        self.stepped.emit(direction, unit)
        e.accept()

    def wheelEvent(self, e) -> None:
        self.wheeled.emit(e)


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
        self._collapsed: set[str] = set()  # keys of the shot page's collapsed groups, see _remember
        self.setMinimumWidth(280)
        empty = QLabel("Click a section or a shot to edit it.\n\nRight-click the section lane to add "
                       "or remove sections. Drag the white handles to move them.")
        empty.setWordWrap(True)
        empty.setAlignment(Qt.AlignmentFlag.AlignTop)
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
        self.s_meter.setToolTip("Beats per bar for this section. Bars run on from the section before unless this changes the "
                                "time signature, which starts a new bar on its first beat. Leave empty "
                                "for the project's time signature (Beats & transitions tab). 6/8, 9/8 and 12/8 count dotted-"
                                "quarter beats, so 6/8 has two beats a bar, each split in three.")
        self.s_every = QSpinBox(minimum=0, maximum=64)
        self.s_every.setSpecialValueText("default")
        self.s_layout = QComboBox()
        self.s_layout.addItems(self.registry.names("layouts"))
        self.s_pattern = QComboBox()
        self.s_pattern.addItem("None: every shot gets new clips", None)
        self.s_pattern.addItem("Alternate sides: keep the middle playing, swap left, then right...", "alternate")
        self.s_pattern.addItem("Alternate sides, right first: keep the middle playing, swap right, then left...",
                               "alternate_reverse")
        self.s_pattern.setToolTip("For generated shots. With a triptych and 1 beat per cut, the centre clip plays "
                                  "on while the left and right thirds take turns swapping to a new clip. "
                                  "Uses panel_drop unless you pick transitions (the panel_* ones swap only "
                                  "the changing third).")
        self.s_trans = QListWidget()
        self.s_trans.setMaximumHeight(140)
        for name in self.registry.names("transitions"):
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.s_trans.addItem(item)
        self.s_color = QPushButton("Color…")
        self.s_group = QLineEdit(objectName="s_group", placeholderText="none")
        self.s_group.setToolTip("Sections that sound alike share a letter (A, B, C...). Suggest sections fills "
                                "this in; change it if two parts are really the same (or not).")
        self.s_energy = QComboBox(objectName="s_energy")
        self.s_energy.addItem("—", None)
        for level in ENERGY_LEVELS:
            self.s_energy.addItem(level, level)
        self.s_energy.setToolTip("How intense this part of the song is, relative to the rest. Suggest sections "
                                 "measures it; set it yourself if it got it wrong.")
        self.s_preset = QComboBox(objectName="s_preset")
        self.s_preset.addItem("—", None)
        for preset in builtin_presets():
            self.s_preset.addItem(f"{preset.name} ({'/'.join(preset.energy)})", preset.name)
            self.s_preset.setItemData(self.s_preset.count() - 1, f"{preset.description}\n{preset.summary()}",
                                      Qt.ItemDataRole.ToolTipRole)
        self.s_preset.setToolTip("A ready-made look: pace, layouts, transitions, effects. Picking one styles "
                                 "this section and every other section in its repeat group, replacing those "
                                 "settings below (Undo brings them back). You can still edit them afterwards.")
        self.s_info = QLabel()
        self.s_info.setWordWrap(True)
        f.addRow("Name", self.s_name)
        f.addRow("Tempo (BPM)", self.s_bpm)
        f.addRow("Time signature", self.s_meter)
        f.addRow("Cut every N beats", self.s_every)
        f.addRow("Layout", self.s_layout)
        f.addRow("Pattern", self.s_pattern)
        f.addRow("Repeat group", self.s_group)
        f.addRow("Energy", self.s_energy)
        f.addRow("Style preset", self.s_preset)
        f.addRow("Transitions\n(none = global)", self.s_trans)
        # Variety overrides: a partly-checked box follows the project's setting (Settings tab).
        vbox = QVBoxLayout()
        self.s_variety: dict[str, QCheckBox] = {}
        for name, text, tip in (*VARIETY_LABELS, WILD_CARD_LABEL):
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
        meter_edit = self.s_meter.lineEdit()
        assert meter_edit is not None  # the combo is editable
        self._meter_edit = meter_edit
        meter_edit.editingFinished.connect(self._meter_edited)
        self.s_meter.activated.connect(lambda _i: self._meter_edited())
        self.s_layout.currentTextChanged.connect(setter("layout", self.s_layout.currentText))
        self.s_pattern.currentIndexChanged.connect(setter("pattern", self.s_pattern.currentData))
        self.s_trans.itemChanged.connect(setter("transitions", lambda: [
            self.s_trans.item(i).text() for i in range(self.s_trans.count())
            if self.s_trans.item(i).checkState() == Qt.CheckState.Checked] or None))
        self.s_patterns.itemChanged.connect(lambda _i: self._patterns_edited())
        self.s_color.clicked.connect(self._pick_color)
        self.s_group.editingFinished.connect(setter("group", lambda: self.s_group.text().strip().upper() or None))
        self.s_energy.currentIndexChanged.connect(setter("energy", self.s_energy.currentData))
        self.s_effects.edited.connect(setter("effects", lambda: self.s_effects.specs() or None))
        self.s_preset.activated.connect(lambda _i: self._preset_picked())
        return w

    def _preset_picked(self) -> None:
        if self._loading or self._section_spec is None:
            return
        i, name = self._section_spec, self.s_preset.currentData()
        self.changed.emit(lambda project, tl: apply_preset_to_group(project, i, name), False)

    def _patterns_edited(self) -> None:
        ticked = [self.s_patterns.item(i).text() for i in range(self.s_patterns.count())
                  if self.s_patterns.item(i).checkState() == Qt.CheckState.Checked] or None

        def apply(spec):
            v = spec.variety or SectionVariety()
            v.patterns = ticked
            spec.variety = None if all(getattr(v, f) is None for f in vars(v)) else v
        self._emit_section(apply)

    def _variety_edited(self, name: str) -> None:
        state = self.s_variety[name].checkState()
        value = None if state == Qt.CheckState.PartiallyChecked else state == Qt.CheckState.Checked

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
        self._meter_edit.setPlaceholderText(f"project ({project.beats.time_signature})")
        self.s_meter.setStyleSheet("")
        self.s_every.setValue(spec.every or 0)
        self.s_layout.setCurrentText(spec.layout)
        self.s_pattern.setCurrentIndex(max(0, self.s_pattern.findData(spec.pattern)) if spec.pattern else 0)
        self.s_group.setText(spec.group or "")
        self.s_energy.setCurrentIndex(max(0, self.s_energy.findData(spec.energy)) if spec.energy else 0)
        self.s_preset.setCurrentIndex(max(0, self.s_preset.findData(spec.preset)) if spec.preset else 0)
        pool = set(spec.transitions or [])
        for i in range(self.s_trans.count()):
            it = self.s_trans.item(i)
            it.setCheckState(Qt.CheckState.Checked if it.text() in pool else Qt.CheckState.Unchecked)
        self.s_effects.set_specs(spec.effects or [])
        from ezmvm.patterns import available
        own = set(spec.variety.patterns or []) if spec.variety else set()
        self.s_patterns.clear()
        for name in available(project):
            it = QListWidgetItem(name)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if name in own else Qt.CheckState.Unchecked)
            self.s_patterns.addItem(it)
        for name, box in self.s_variety.items():
            setting = getattr(spec.variety, name, None) if spec.variety else None
            box.setCheckState(Qt.CheckState.PartiallyChecked if setting is None else
                              Qt.CheckState.Checked if setting else Qt.CheckState.Unchecked)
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
        fx = self.h_fx_box = CollapsibleBox("Effects")
        fx.toggled.connect(partial(self._remember, "effects"))
        fx_lay = QVBoxLayout(fx.body)
        fx_lay.setContentsMargins(0, 0, 0, 0)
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

    def _emit_slot(self, j: int, changes: dict) -> None:
        """A slot field changed: pin the shot (and the clip the slot shows, see edit.edit_slot)."""
        if self._loading or self._shot is None:
            return
        k = self._shot
        self.changed.emit(lambda project, tl: edit.edit_slot(project, tl, k, j, **changes), True)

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
        shot = tl.shots[index]
        self._shot = index
        refocus = self._focused_slot_field()
        self._loading = True
        beats = edit.beats_in(tl, index)
        self.h_info.setText(shot_summary(tl, index))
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
        n_fx = len(shot.effects or [])
        self.h_fx_box.set_title("Effects", f"({n_fx} on)" if n_fx else "(none)")
        self.h_fx_box.set_expanded("effects" not in self._collapsed)

        while self.h_slots.count():
            item = self.h_slots.takeAt(0)
            old = item.widget() if item is not None else None
            if old is not None:
                old.hide()  # deleteLater alone leaves it painted until the next event loop
                old.setParent(None)
                old.deleteLater()
        prev_slots = self.registry.get("layouts", tl.shots[index - 1].layout).slots if index > 0 else []
        for j, slot_name in enumerate(self.registry.get("layouts", shot.layout).slots):
            spec_slot = spec_shot.slots[j] if spec_shot and j < len(spec_shot.slots) else None
            resolved = shot.slots[j] if j < len(shot.slots) else None
            box = SlotEditor(j, slot_name, spec_slot, resolved, prev_slots, slot_notes(project, resolved))
            box.edited.connect(partial(self._emit_slot, j))
            key = f"slot:{slot_name}"
            box.set_expanded(key not in self._collapsed)
            box.toggled.connect(partial(self._remember, key))
            self.h_slots.addWidget(box)
        self._loading = False
        self.setCurrentIndex(2)
        if refocus:
            target = self.findChild(QWidget, refocus)
            if target is not None and target.isEnabled():
                target.setFocus(Qt.FocusReason.OtherFocusReason)

    def _remember(self, key: str, expanded: bool) -> None:
        """Keep a group's collapsed state for the rest of the session, so it survives selecting another shot.
        Slots are remembered by name ("left", "main"...), so collapsing "left" applies to every layout's left."""
        if expanded:
            self._collapsed.discard(key)
        else:
            self._collapsed.add(key)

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


class SlotEditor(CollapsibleBox):
    """The inspector's fields for one slot of the selected shot. Emits each edit as a dict of changed fields."""

    edited = Signal(dict)

    def __init__(self, j: int, slot_name: str, spec_slot: SlotSpec | None, resolved: Slot | None,
                 prev_slots: list[str], notes: list[str]) -> None:
        super().__init__(f"Slot: {slot_name}")
        g = QFormLayout(self.body)
        g.setContentsMargins(4, 0, 4, 0)
        if resolved is not None and resolved.clip is not None:
            self.set_title(f"Slot: {slot_name}", f"· {resolved.clip.name}")  # which clip, even when collapsed
        label = QLineEdit(spec_slot.label if spec_slot and spec_slot.label else "")
        label.setPlaceholderText(resolved.label if resolved is not None else "")
        clip = FilePicker("Choose clip", VIDEO_FILTER)
        clip.setText(spec_slot.clip if spec_slot and spec_slot.clip else "")
        if resolved is not None and resolved.clip is not None:  # the sequencer's pick, kept if the slot is edited
            clip.edit.setPlaceholderText(f"picked: {resolved.clip.name}")
        start = QDoubleSpinBox(minimum=0, maximum=24 * 3600, decimals=2, suffix=" s")
        start.setValue(spec_slot.start if spec_slot else 0)
        _commit_on_finish(start)
        g.addRow("Label", label)
        follow = QComboBox()
        follow.addItem("No: its own clip", None)
        for prev_name in prev_slots:
            follow.addItem(f"Yes: the previous shot's '{prev_name}' slot", prev_name)
        follow.setToolTip("Keep playing a clip from the previous shot, from where it left off, at the same "
                          "speed and in the same place on screen, so the new panel shows a window of it. Use it so the "
                          "halves of a split carry on through squeeze_in, or to drop clips in over a full-frame one.")
        follow.setCurrentIndex(max(0, follow.findData(spec_slot.follow)) if spec_slot and spec_slot.follow else 0)
        follow.setEnabled(follow.count() > 1)
        g.addRow("Continues", follow)
        g.addRow("Clip", clip)
        g.addRow("Clip starts at", start)
        following = follow.currentData() is not None
        align = QComboBox()
        align.addItem("Same place as before" if following else "Center", None)
        for value, text in (("left", "Left"), ("center", "Center"), ("right", "Right")):
            if following or value != "center":
                align.addItem(text, value)
        align.setToolTip("Which side of a clip wider than its panel stays in view; the rest is cut off on the "
                         "other side. Left lines the clip's left edge up with the panel's, Right its right edge. "
                         "A continued clip keeps its place on screen unless you set this, which re-frames it at "
                         "the cut.")
        align.setCurrentIndex(max(0, align.findData(spec_slot.align)) if spec_slot and spec_slot.align else 0)
        g.addRow("Align", align)
        sync = QCheckBox("Line up marked beats with the music")
        sync.setToolTip("Move the in-point (and nudge the speed up to 10%) so the clip's marked visual "
                        "beats land on the music's beats. Untick to keep the in-point exactly as set.")
        sync.setChecked(not (spec_slot and spec_slot.sync is False))
        g.addRow("Beat sync", sync)
        for note in notes:
            text = QLabel(note)
            text.setWordWrap(True)
            if note.startswith("✕"):
                text.setObjectName(f"slot{j}.invalid")
                text.setStyleSheet(f"color: {INVALID.name()}; font-weight: bold")
                self.set_title(f"Slot: {slot_name}", "✕ invalid")  # still visible when collapsed
                self.header.setStyleSheet(f"QToolButton {{ font-weight: bold; border: none; color: {INVALID.name()}; }}")
            g.addRow("", text)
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

        def emit(**change) -> None:
            self.edited.emit(change)
        sound.toggled.connect(lambda on: emit(audio=True if on else None))
        vol.valueChanged.connect(lambda v: emit(volume=None if v == 100 else v / 100))
        sync.toggled.connect(lambda on: emit(sync=None if on else False))
        label.editingFinished.connect(lambda: emit(label=label.text().strip() or None))
        clip.edit.editingFinished.connect(lambda: emit(clip=clip.text() or None))
        clip.edit.textChanged.connect(lambda _t: emit(clip=clip.text() or None) if not clip.edit.hasFocus() else None)
        start.valueChanged.connect(lambda v: emit(start=v))
        align.currentIndexChanged.connect(lambda _i: emit(align=align.currentData()))
        for w in (clip, start, sync):
            w.setEnabled(not following)
        fields: tuple[tuple[str, QWidget], ...] = (
            ("label", label), ("follow", follow), ("clip", clip.edit), ("start", start), ("sync", sync),
            ("sound", sound), ("volume", vol), ("align", align))
        for name, field in fields:
            field.setObjectName(f"slot{j}.{name}")
        follow.currentIndexChanged.connect(lambda _i: emit(follow=follow.currentData()))


@contextmanager
def _wait_cursor():
    from PySide6.QtWidgets import QApplication
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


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
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setIconSize(QSize(128, 72))
        self.setGridSize(QSize(150, 118))
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setWordWrap(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def mimeData(self, items):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(it.data(Qt.UserRole)) for it in items])
        return data

    def populate(self, entries: list[BinEntry], thumbs: dict[str, QPixmap], need: float | None = None,
                 shape: str = "all", selection: set[str] | frozenset[str] = frozenset(),
                 panel: str | None = None) -> None:
        """Show the clips of one shape, in app.bin_rows order: the selected shot's or section's clips first and
        tinted, placed clips in bold, too-short ones and ones that can't fill the selected panel grayed out."""
        selected = {it.data(Qt.ItemDataRole.UserRole) for it in self.selectedItems()}
        self.clear()
        dim = self.palette().text().color()
        dim.setAlpha(110)
        tint = QColor(CLIP_MARK)
        tint.setAlpha(90)
        self.blockSignals(True)  # clear() and re-adding would announce a selection change per item
        for row in bin_rows(entries, need, shape, selection, panel):
            e = row.entry
            item = QListWidgetItem(e.label)
            item.setData(Qt.ItemDataRole.UserRole, e.path)
            item.setData(Qt.ItemDataRole.UserRole + 2, e.placed)
            item.setData(Qt.ItemDataRole.UserRole + 3, row.in_selection)
            if row.in_selection:
                item.setBackground(tint)
            item.setToolTip(row.tooltip(need))
            if e.placed:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            if e.path in thumbs:
                item.setIcon(QIcon(thumbs[e.path]))
            if row.dimmed:
                item.setForeground(dim)
                item.setData(Qt.ItemDataRole.UserRole + 1, True)
                if e.path in thumbs:  # a faded thumbnail too
                    item.setIcon(QIcon(QIcon(thumbs[e.path]).pixmap(self.iconSize(), QIcon.Mode.Disabled)))
            self.addItem(item)
            item.setSelected(e.path in selected)
        self.blockSignals(False)
        self.itemSelectionChanged.emit()

    def selected_paths(self) -> set[str]:
        return {it.data(Qt.ItemDataRole.UserRole) for it in self.selectedItems()}


ZOOM_IN_KEYS = ("Ctrl+=", "Ctrl++", "Ctrl+Shift+=", "Ctrl+Shift++")  # Ctrl is Cmd on a Mac
ZOOM_OUT_KEYS = ("Ctrl+-", "Ctrl+_", "Ctrl+Shift+-", "Ctrl+Shift+_")


class TimelineEditor(QWidget):
    """The Timeline tab. `base()` returns the project being edited (mutable), `current()` returns
    a resolved copy that includes the other tabs' settings."""

    analysed = Signal(object)  # the SongAnalysis after each (re-)analysis, or None when there is none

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
        self.analysis: SongAnalysis | None = None
        self.tl: Timeline | None = None
        self._out_size = (1920, 1080)  # the output size the timeline was built for
        self._taps: list[float] = []
        self._tap_section: int | None = None
        self._dragging = False  # a section boundary drag is in progress (one undo step for all of it)

        self.canvas = TimelineCanvas(registry)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidget(self.canvas)
        self.scroll_area.setWidgetResizable(False)
        self.scroll_area.setFixedHeight(HEIGHT + 24)
        self.inspector = Inspector(registry)

        bar = FlowLayout(spacing=6)
        self.play_btn = QToolButton(text="▶ Play")
        self.play_btn.setToolTip("Play / pause (Space)")
        add_btn = QToolButton(text="+ Section at playhead")
        add_btn.setToolTip("Split the section under the playhead (S)")
        suggest_btn = QToolButton(text="Suggest sections…", objectName="suggest_sections")
        suggest_btn.setToolTip("Find where the song changes, which parts repeat and how hard each hits, then "
                               "review the suggestions before they replace the sections")
        self.tap_btn = QToolButton(text="Tap tempo")
        self.tap_btn.setToolTip("While playing, tap T on the beat (4+ taps) to set the section's tempo (with "
                                "Steady beats on: the song's tempo). A tap close to the detected tempo takes the "
                                "detected one, which is far more precise; taps set the phase only without key beats.")
        zoom_in, zoom_out = QToolButton(text="Zoom +"), QToolButton(text="Zoom −")
        zoom_in.setToolTip("Zoom in (Ctrl/Cmd and = or +)")
        zoom_out.setToolTip("Zoom out (Ctrl/Cmd and - or _)")
        undo, redo = QToolButton(text="Undo"), QToolButton(text="Redo")
        self.key_btn = QToolButton(text="Key beat", objectName="key_beat")
        self.key_btn.setToolTip("Add a key beat at the playhead, or remove the one there (K). A key beat is a "
                                "time a beat is known to land on: the beats from it to the next key beat are "
                                "lined up to it, and it forces a cut. The first one is beat 1 of bar 1 (a "
                                "Lead-in section ends on it). Drag a flag, or press [ and ], to nudge it.")
        self.steady_box = QCheckBox("Steady beats", objectName="steady_grid")
        self.steady_box.setToolTip("Space the beats evenly from the key beats at the song's tempo, wherever the "
                                   "detector heard hits. For songs whose real beat is quiet or silent (a cymbal "
                                   "under a syncopated kick). Off: follow the detected beats. Set a key beat on a "
                                   "real beat near the start, and one near the end to pin the tempo exactly.")
        self.tempo_box = QDoubleSpinBox(minimum=0, maximum=400, decimals=2, singleStep=0.1, objectName="song_bpm")
        self.tempo_box.setSpecialValueText("BPM: auto")
        self.tempo_box.setSuffix(" BPM")
        self.tempo_box.setKeyboardTracking(False)
        self.tempo_box.setToolTip("The steady grid's tempo. Auto fits it to the detected beats (precise to a "
                                  "hundredth of a BPM when the detector found the right tempo); type one or tap T "
                                  "if it didn't.")
        self.grid_box = QComboBox()
        for n in SUBDIVISIONS:
            self.grid_box.addItem(f"Grid: {SUBDIVISION_NAMES[n]}", n)
        self.grid_box.setToolTip("Divide each beat into halves, thirds or quarters: the grid lines in the beat "
                                 "lane, where right-click splits land, the step of a shot's length, and where "
                                 "dragged section boundaries snap (hold Alt to drag freely).")
        self.status = QLabel()
        for wdg in (self.play_btn, add_btn, suggest_btn, self.tap_btn, self.key_btn, self.steady_box, self.tempo_box,
                    zoom_in, zoom_out, undo, redo, self.grid_box):
            bar.addWidget(wdg)
        bar.addWidget(self.status)

        right = QSplitter(Qt.Orientation.Horizontal)
        top = QWidget()
        tl_lay = QVBoxLayout(top)
        tl_lay.setContentsMargins(0, 0, 0, 0)
        tl_lay.addWidget(self.scroll_area)
        legend = QLabel("Dashed shots are generated from the section's rules; solid ones are pinned. "
                        "Orange ticks are cuts, diamonds are transitions. Ctrl+wheel zooms.")
        legend.setWordWrap(True)
        tl_lay.addWidget(legend)
        bin_bar = FlowLayout(spacing=6)
        bin_bar.addWidget(QLabel("<b>Clips</b> (drag onto a shot; vertical clips suit the columns of a triptych; "
                                 "double-click to mark beats)"))
        add_clips_btn = QPushButton("Add clips…")
        rm_clips_btn = QPushButton("Remove")
        self.fill_btn = fill = QPushButton("Fill empty slots", objectName="fill_empty")
        self.footage_box = QCheckBox("Show footage")
        self.footage_box.setToolTip("Show the clips the final render would use, here and in the animatic")
        self.shape_filter = QComboBox()
        for text, value in SHAPE_FILTERS:
            self.shape_filter.addItem(text, value)
        self.shape_filter.setToolTip("Show only clips of one shape (as displayed). Square means within 5% of 1:1; "
                                     "vertical is taller than that, horizontal wider.")
        bin_widgets: list[QWidget] = [self.shape_filter, add_clips_btn, rm_clips_btn, fill, self.footage_box]
        for bw in bin_widgets:
            bin_bar.addWidget(bw)
        tl_lay.addLayout(bin_bar)
        self.bin = ClipBin()
        tl_lay.addWidget(self.bin, 1)
        add_clips_btn.clicked.connect(self._browse_clips)
        rm_clips_btn.clicked.connect(lambda: self._remove_selected_clips())
        fill.clicked.connect(self.fill_empty_slots)
        self.bin.itemDoubleClicked.connect(lambda it: self.mark_beats_cb(it.data(Qt.ItemDataRole.UserRole)))
        self.footage_box.toggled.connect(self._toggle_footage)
        self.shape_filter.currentIndexChanged.connect(lambda _i: self._show_bin())
        self.bin.itemSelectionChanged.connect(self._mark_clips)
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
        self.canvas.drop_misfits = self._drop_misfits
        self.canvas.thumbs = self.thumbs
        self.inspector.changed.connect(self._apply_inspector)
        self.play_btn.clicked.connect(self.toggle_play)
        add_btn.clicked.connect(lambda: self.add_section(self.canvas.playhead))
        suggest_btn.clicked.connect(lambda: self.suggest_sections())
        self.tap_btn.clicked.connect(self.tap)
        zoom_in.clicked.connect(lambda: self.zoom(1.5))
        zoom_out.clicked.connect(lambda: self.zoom(1 / 1.5))
        undo.clicked.connect(self.undo)
        redo.clicked.connect(self.redo)
        self.grid_box.currentIndexChanged.connect(self._grid_changed)
        self.steady_box.toggled.connect(self._steady_changed)
        self.tempo_box.valueChanged.connect(self._tempo_changed)
        self.key_btn.clicked.connect(lambda: self.toggle_key_beat(self.canvas.playhead))
        self.canvas.key_dragged.connect(self._drag_key)
        for key, fn in (("Space", self.toggle_play), ("T", self.tap), ("S", lambda: self.add_section(self.canvas.playhead)),
                        ("K", lambda: self.toggle_key_beat(self.canvas.playhead)), ("Esc", self.clear_selection),
                        ("[", lambda: self.nudge_key_beat(-KEY_NUDGE)), ("]", lambda: self.nudge_key_beat(KEY_NUDGE)),
                        (QKeySequence.StandardKey.Undo, self.undo), (QKeySequence.StandardKey.Redo, self.redo),
                        (QKeySequence.StandardKey.Delete, lambda: self.remove_shot())):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
        # Zoom like a web browser: Ctrl/Cmd with = or + zooms in, with - or _ zooms out (shifted or not, any layout).
        for keys, factor in ((ZOOM_IN_KEYS, 1.5), (ZOOM_OUT_KEYS, 1 / 1.5)):
            for key in keys:
                sc = QShortcut(QKeySequence(key), self)
                sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
                sc.activated.connect(partial(self.zoom, factor))
        self.canvas.wheeled.connect(self._wheel)
        self.canvas.stepped.connect(self.step)

        self.player: QMediaPlayer | None = None
        if HAS_PLAYBACK:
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
        self._tick_clock: float | None = None  # time.monotonic() when the playhead was last read from the player
        self._loaded_media: str | None = None
        self._pending_seek: int | None = None
        self._media_offset: float | None = None
        self._built_from: str | None = None  # _state_key of the project self.tl was built from
        self._preview = PreviewAudio()

    # ------------------------------------------------------------ data
    def reset(self) -> None:
        """Forget the last project: its undo history, song analysis and selection (a new one was opened)."""
        self.history = edit.History()
        self.analysis = None
        self.inspector.clear()
        self.canvas.selected_shot = self.canvas.selected_section = None
        self._sync_fill_button()
        self.canvas.play_start.reset()
        self.canvas.playhead = 0.0
        self.analysed.emit(None)

    def reload(self, force: bool = False) -> None:
        """Re-analyse the song if it changed, then re-resolve and redraw."""
        p = self.current()
        key = song_key(p)
        if key is None:
            self.analysis, self.tl = None, None
            self.canvas.message = "Choose a song on the first tab to start."
            self.canvas.set_data(None, None)
            self.analysed.emit(None)
            return
        if not force and self.analysis is not None and self.analysis.key == key and self.tl is not None \
                and self._built_from == self._state_key(p):
            return  # nothing changed since the timeline was last built (e.g. switching tabs back and forth)
        if force or self.analysis is None or self.analysis.key != key:
            from PySide6.QtWidgets import QApplication
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.analysis = analyse_song(p, self.registry)
                duration = self.analysis.duration
                if self.canvas.pps == 40.0 and self.scroll_area.viewport().width() > 100:
                    self.canvas.pps = max(4.0, (self.scroll_area.viewport().width() - 60) / duration)
            except Exception as exc:
                self.analysis, self.tl = None, None
                self.canvas.message = f"Could not analyse the song: {exc}"
                self.canvas.set_data(None, None)
                self.analysed.emit(None)
                return
            finally:
                QApplication.restoreOverrideCursor()
            self.analysed.emit(self.analysis)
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

    def refresh(self) -> bool:
        """Re-resolve the timeline from the project and redraw. Returns whether the timeline could be built."""
        if self.analysis is None:
            self.reload()
            return self.tl is not None
        # Keep the choreography buildable: an edit (say, a new layout) can leave the next shot continuing a
        # slot that's gone. Drop those links rather than refuse to build every edit from then on.
        repaired = edit.repair_follows(self.base(), self.registry, self.tl)
        current = self.current()
        self._built_from = None
        self.footage_box.blockSignals(True)
        self.footage_box.setChecked(current.animatic.use_clips)
        self.footage_box.blockSignals(False)
        self.grid_box.blockSignals(True)
        self.grid_box.setCurrentIndex(max(0, self.grid_box.findData(current.beats.subdivision)))
        self.grid_box.blockSignals(False)
        self.canvas.subdivision = current.beats.subdivision
        self.steady_box.blockSignals(True)
        self.steady_box.setChecked(current.beats.grid == STEADY)
        self.steady_box.blockSignals(False)
        self.tempo_box.blockSignals(True)
        self.tempo_box.setValue(current.beats.bpm or 0)
        self.tempo_box.blockSignals(False)
        self.tempo_box.setEnabled(current.beats.grid == STEADY)
        try:
            self.tl = build_timeline(current, self.analysis.beats, self.analysis.duration,
                                     self.registry, footage=current.animatic.use_clips, catalog=ProbeCatalog())
        except Exception as exc:
            self.status.setText(f"⚠ {exc}")
            return False
        self._out_size = (current.output.width, current.output.height)
        self.canvas.key_beats = resolve_keys(current, self.analysis.beats)
        self._populate_bin(current)
        self._built_from = self._state_key(current) or None
        n_pinned = sum(1 for s in self.tl.shots if s.spec_index is not None)
        self.status.setText(f"{len(self.tl.sections)} sections, {len(self.tl.shots)} shots ({n_pinned} pinned)"
                            + "".join(f". Fixed {note}" for note in repaired))
        self.canvas.set_data(self.tl, self.analysis)
        self._sync_fill_button()  # a renamed or removed section
        # Keep the inspector in sync with what's selected.
        if self.canvas.selected_shot is not None and self.canvas.selected_shot < len(self.tl.shots):
            self.inspector.show_shot(self.base(), self.tl, self.canvas.selected_shot)
        elif self.canvas.selected_section is not None and self.canvas.selected_section < len(self.tl.sections):
            self.inspector.show_section(self.base(), self.tl, self.canvas.selected_section)
        return True

    def apply(self, fn: Callable[[Project, Timeline], object]) -> bool:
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
        if not self.refresh():
            # The edit left a project the timeline can't be built from: take it back rather than leave the
            # view stuck on the old timeline while later edits pile up unseen.
            problem = self.status.text()
            self.history.undo(project)
            self.refresh()
            self.status.setText(f"{problem} (change undone)")
            return False
        return True

    @property
    def _built(self) -> Timeline:
        """The resolved timeline. Editing actions only run once there is one (the canvas is empty before)."""
        assert self.tl is not None
        return self.tl

    # ------------------------------------------------------------ actions
    def select_shot(self, k: int, slot: int | None = None) -> None:
        if slot is not None:
            self.canvas.selected_slot = slot
        self.canvas.selected_shot, self.canvas.selected_section = k, None
        self.canvas.update()
        self._show_bin()
        edit.ensure_sections(self.base())
        self.inspector.show_shot(self.base(), self._built, k)

    def select_section(self, i: int) -> None:
        self.canvas.selected_section, self.canvas.selected_shot, self.canvas.selected_slot = i, None, None
        self.canvas.update()
        self._show_bin()
        edit.ensure_sections(self.base())
        self.inspector.show_section(self.base(), self._built, i)

    def clear_selection(self) -> None:
        """Esc: select nothing (Fill empty slots then works on the whole project)."""
        self.canvas.selected_section = self.canvas.selected_shot = self.canvas.selected_slot = None
        self.canvas.update()
        self.inspector.clear()
        self._show_bin()

    def add_section(self, at: float) -> None:
        if self.apply(lambda p, tl: edit.add_section(p, tl, at)):
            self.select_section(edit.section_at(self._built, at))

    def suggest_sections(self, dialog=None) -> bool:
        """Open the Suggest sections dialog; on Apply, replace the sections (one undo step). Returns applied.
        Tests pass a ready `dialog` (anything with exec() and .suggestions)."""
        if self.tl is None:
            return False
        if dialog is None:
            from ezmvm.gui.section_suggest import SectionSuggestDialog
            project = self.current()
            dialog = SectionSuggestDialog(self, lambda o: suggest_song_sections(project, self.registry, o),
                                          pinned=edit.pinned_shot_count(self.base()))
        if not dialog.exec() or not dialog.suggestions:
            return False
        found = list(dialog.suggestions)
        styled = bool(getattr(dialog, "style_sections", False))

        def replace(p: Project, tl: Timeline) -> None:
            edit.apply_section_suggestions(p, found)
            if styled:
                apply_presets(p)
        if not self.apply(replace):
            return False
        self.inspector.clear()
        self.canvas.selected_section = self.canvas.selected_shot = None
        self._sync_fill_button()
        self.status.setText(f"{len(found)} sections suggested. Drag a boundary to move it; Undo restores the old ones.")
        return True

    def remove_section(self, i: int) -> None:
        idx = self._built.sections[i].spec_index
        if self.apply(lambda p, tl: edit.remove_section(p, idx)):
            self.inspector.clear()
            self.canvas.selected_section = None
            self._sync_fill_button()

    def rename_section(self, i: int) -> None:
        spec_i = self._built.sections[i].spec_index
        name, ok = QInputDialog.getText(self, "Rename section", "Name", text=self._built.sections[i].name)
        if ok and name.strip():
            self.apply(lambda p, tl: setattr(p.sections[spec_i], "name", name.strip()))

    def _drag_boundary(self, i: int, t: float, finished: bool) -> None:
        spec_i = self._built.sections[i].spec_index
        project = self.base()
        if not self._dragging:
            self.history.record(project)
            self._dragging = True
        from PySide6.QtWidgets import QApplication
        if not QApplication.keyboardModifiers() & Qt.KeyboardModifier.AltModifier:
            t = self.snap(t)
        was = project.sections[spec_i].start
        edit.move_section_start(project, spec_i, t, self._built.duration)
        if not self.refresh():  # can't build there: stay at the last place that worked
            problem = self.status.text()
            project.sections[spec_i].start = was
            self.refresh()
            self.status.setText(problem)
        if finished:
            self._dragging = False

    # ------------------------------------------------------------ key beats
    def _removable_key(self, i: int) -> bool:
        p = self.base()
        k = key_beats(p)[i]
        return any(abs(k - h) <= KEY_SAME for h in p.beats.key_beats)

    def toggle_key_beat(self, t: float) -> None:
        """Add a key beat at t, or remove the one there (within a few pixels)."""
        if self.tl is None:
            return
        near = edit.key_beat_near(self.base(), t, within=max(KEY_SAME, HANDLE / self.canvas.pps))
        if near is None:
            done: list[float] = []
            if self.apply(lambda p, tl: done.append(edit.add_key_beat(p, t, tl.duration))):
                first = key_beats(self.base())[0] == done[0]
                self.status.setText(f"Key beat at {done[0]:.3f} s" + (" (the first beat)" if first else ""))
        elif self._removable_key(near):
            at = key_beats(self.base())[near]
            if self.apply(lambda p, tl: edit.remove_key_beat(p, at)):
                self.status.setText(f"Removed the key beat at {at:.3f} s")
        else:
            self.status.setText("The Lead-in ends on the first beat: drag its flag to move it")

    def nudge_key_beat(self, dt: float) -> None:
        """[ and ]: move the key beat nearest the playhead 10 ms earlier or later."""
        if self.tl is None or not self.canvas.key_beats:
            return
        i = edit.key_beat_near(self.base(), self.canvas.playhead, within=float("inf"))
        if i is None:
            return
        target = self.canvas.key_beats[i] + dt
        done: list[float] = []
        if self.apply(lambda p, tl: done.append(edit.move_key_beat(p, i, target, tl.duration))):
            self.status.setText(f"Key beat nudged to {done[0]:.3f} s")

    def _drag_key(self, i: int, t: float, finished: bool) -> None:
        """A key beat flag dragged: free (no snapping), since it is there to fine-tune where the beat lands."""
        project = self.base()
        if not self._dragging:
            self.history.record(project)
            self._dragging = True
        if i < len(key_beats(project)):
            used = edit.move_key_beat(project, i, t, self._built.duration)
            keys = key_beats(project)
            self.canvas._key_drag = int(np.argmin([abs(k - used) for k in keys]))  # it may pass a neighbour
            self.refresh()
        if finished:
            self._dragging = False

    def _steady_changed(self, on: bool) -> None:
        project = self.base()
        self.history.record(project)
        project.beats.grid = STEADY if on else DETECTED
        self.refresh()
        if on and self.analysis is not None:
            tempo = song_tempo(project, self.analysis.beats)
            hint = "" if key_beats(project) else " Add a key beat (K) on a real beat to set where it starts."
            self.status.setText(f"Steady beats at {tempo:.2f} BPM.{hint}" if tempo else "Steady beats: no tempo found; set one.")

    def _tempo_changed(self, bpm: float) -> None:
        project = self.base()
        self.history.record(project)
        project.beats.bpm = round(bpm, 3) or None
        self.refresh()

    def _grid_changed(self, _i: int) -> None:
        self.base().beats.subdivision = int(self.grid_box.currentData())
        self.refresh()

    def snap(self, t: float) -> float:
        """t moved to the nearest point of the toolbar grid (beat, half beat...), as long as one is within a
        beat or so: a stretch of the song without beats (silence) is left free."""
        if self.tl is None:
            return t
        sub = self.base().beats.subdivision
        ticks = np.concatenate([sec.grid.ticks(sub) for sec in self._built.sections] or [np.array([])])
        if self.analysis is not None and len(ticks):  # detected beats before the first beat (e.g. a lead-in's)
            ticks = np.concatenate([self.analysis.beats[self.analysis.beats < ticks.min()], ticks])
        if not len(ticks):
            return t
        ticks = np.unique(ticks)
        k = int(np.argmin(np.abs(ticks - t)))
        near = float(ticks[k])
        spacing = float(np.median(np.diff(ticks))) if len(ticks) > 1 else 0.0
        return near if spacing and abs(near - t) <= spacing else t

    def _apply_inspector(self, fn, _needs_pin) -> None:
        self.apply(fn)

    def _context(self, lane: str, t: float, pos) -> None:
        if lane == "rename":
            self.rename_section(edit.section_at(self._built, t))
            return
        self.context_menu(lane, t).exec(pos)

    def context_menu(self, lane: str, t: float) -> QMenu:
        """The right-click menu for a lane at time t (the shots lane also uses canvas.context_slot)."""
        i = edit.section_at(self._built, t)
        menu = QMenu(self)
        if lane in ("ruler", "beats"):
            near = edit.key_beat_near(self.base(), t, within=HANDLE / self.canvas.pps + 0.02)
            if near is None:
                menu.addAction(f"Add key beat at {_fmt_time(t)}", lambda: self.toggle_key_beat(t))
            else:
                key_t = self.canvas.key_beats[near]
                act = menu.addAction(f"Remove key beat at {_fmt_time(key_t)}", lambda: self.toggle_key_beat(key_t))
                if not self._removable_key(near):
                    act.setEnabled(False)
                    act.setText("The first beat ends the Lead-in (drag it, or move the boundary)")
            menu.addSeparator()
        if lane in ("sections", "ruler", "wave", "beats"):
            menu.addAction(f"Add section at {_fmt_time(t)}", lambda: self.add_section(t))
            menu.addAction(f"Rename '{self._built.sections[i].name}'…", lambda: self.rename_section(i))
            act = menu.addAction(f"Delete '{self._built.sections[i].name}'", lambda: self.remove_section(i))
            act.setEnabled(len(self._built.sections) > 1)
            menu.addSeparator()
            menu.addAction("Suggest sections from the song…", lambda: self.suggest_sections())
        elif lane == "shots":
            k = edit.shot_at(self._built, t)
            shot = self._built.shots[k]
            at = None
            try:
                at, kind = edit.split_point(self.base(), self._built, k, t)
                split = menu.addAction(f"Split shot at {'downbeat' if kind == 'downbeat' else 'beat'} "
                                       f"{_fmt_time(at)}", lambda: self.split_shot(k, t))
            except ValueError:
                split = menu.addAction("Split shot (no beat inside it)")
                split.setEnabled(False)
            sub = self.base().beats.subdivision
            try:  # also offer the nearest point of the grid when it isn't the same place
                g_at, g_kind = edit.split_point(self.base(), self._built, k, t, snap=sub)
                if at is None or abs(g_at - at) > 1e-3:
                    menu.addAction(f"Split shot at nearest {g_kind} {_fmt_time(g_at)}",
                                   lambda: self.split_shot(k, t, snap=sub))
            except ValueError:
                pass
            in_section = sum(1 for x in self._built.shots if x.section == shot.section)
            first = k == 0 or self._built.shots[k - 1].section != shot.section
            rm = menu.addAction("Remove shot (the next one takes its time)" if first else
                                "Remove shot (the previous one takes its time)", lambda: self.remove_shot(k))
            if in_section < 2:
                rm.setText("Remove shot (the only one in its section)")
                rm.setEnabled(False)
            self._add_clear_actions(menu, k)
            menu.addSeparator()
            menu.addAction("Pin this shot", lambda: self.apply(lambda p, tl: edit.pin_shot(p, tl, k)))
            spec_i = shot.spec_index
            if spec_i is not None:
                si = self._built.sections[shot.section].spec_index
                menu.addAction("Unpin from here", lambda: self.apply(
                    lambda p, tl: edit.unpin_shots_from(p, si, spec_i)))
        return menu

    def split_shot(self, k: int, at: float, snap: int | None = None) -> None:
        """Split shot k at the downbeat nearest `at` (the nearest beat if it holds no downbeat), or with
        `snap`, at the nearest point of that grid (1 = beat, 2 = half beat, 4 = quarter beat)."""
        result: list = []
        if self.apply(lambda p, tl: result.append(edit.split_shot(p, tl, k, at, snap))):
            t, kind = result[0]
            self.select_shot(edit.shot_at(self._built, t))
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
        shot = self._built.shots[k]
        spec = None
        if shot.spec_index is not None:
            spec = self.base().sections[self._built.sections[shot.section].spec_index].shots[shot.spec_index]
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
            menu.addAction(f"Remove {what}{where}", partial(self.clear_slot, k, j))
        if len(assigned) > 1:
            menu.addAction("Remove all clips from this shot", lambda: self.clear_slot(k, None))

    def undo(self) -> None:
        if self.history.undo(self.base()):
            self.refresh()

    def redo(self) -> None:
        if self.history.redo(self.base()):
            self.refresh()

    def zoom(self, factor: float) -> None:
        """Zoom in (factor > 1) or out, keeping the playhead in the middle of the view where it can be."""
        self.canvas.set_zoom(self.canvas.pps * factor)
        self._scroll_to(self.canvas.playhead, centre=True)

    def _scroll_to(self, t: float, centre: bool = False) -> None:
        """Bring time `t` into view: centred, or (by default) only scrolling when it is near an edge."""
        x = self.canvas.x_at(t)
        bar = self.scroll_area.horizontalScrollBar()
        view = self.scroll_area.viewport().width()
        if centre:
            bar.setValue(int(x - view / 2))
        elif not bar.value() + 40 < x < bar.value() + view - 40:
            bar.setValue(int(x - 80) if x > bar.value() else int(x - view + 80))

    def _wheel(self, e) -> None:
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            t = self.canvas.t_at(e.position().x())
            self.canvas.set_zoom(self.canvas.pps * (1.25 if e.angleDelta().y() > 0 else 0.8))
            self.scroll_area.horizontalScrollBar().setValue(int(self.canvas.x_at(t) - e.position().x()
                                                           + self.scroll_area.horizontalScrollBar().value()))
        else:
            bar = self.scroll_area.horizontalScrollBar()
            bar.setValue(bar.value() - e.angleDelta().y())

    # ------------------------------------------------------------ clips
    def _populate_bin(self, project: Project) -> None:
        self._bin_entries = bin_entries(project, self._built, ProbeCatalog())
        for e in self._bin_entries:
            if e.readable:
                self.loader.request(e.path)
        self._show_bin()

    def _bin_need(self) -> float | None:
        """Footage the selected shot (or the clicked slot of it) needs, or None when no shot is selected."""
        k = self.canvas.selected_shot
        if self.tl is None or k is None or k >= len(self.tl.shots):
            return None
        j = self.canvas.selected_slot
        return edit.footage_needed(self._built, k, j if j is not None and j < len(self._built.shots[k].slots) else None)

    def _bin_panel(self) -> str | None:
        """The selected panel's shape when vertical clips can't fill it (they are grayed out), else None."""
        return selection_panel_shape(self.registry, self.tl, self.canvas.selected_shot, self.canvas.selected_slot,
                                     *self._out_size)

    def _drop_misfits(self, k: int, j: int, paths: list[str]) -> list[str]:
        if self.tl is None or k >= len(self.tl.shots):
            return []
        return drop_misfits(self.registry, self.tl.shots[k].layout, j, paths, *self._out_size, ProbeCatalog())

    def _show_bin(self) -> None:
        self._sync_fill_button()
        selection = selection_clips(self.tl, self.canvas.selected_shot, self.canvas.selected_section)
        self.bin.populate(self._bin_entries, self.thumbs, self._bin_need(), self.shape_filter.currentData(),
                          selection, self._bin_panel())
        if selection:
            self.bin.scrollToTop()

    def _mark_clips(self) -> None:
        """Outline the timeline panels that show the clips selected in the bin."""
        marked = self.bin.selected_paths()
        if marked != self.canvas.marked_clips:
            self.canvas.marked_clips = marked
            self.canvas.update()

    def _thumb_ready(self, path: str, image: str) -> None:
        self.thumbs[path] = QPixmap(image)
        for i in range(self.bin.count()):
            item = self.bin.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == path:
                icon = QIcon(self.thumbs[path])
                if item.data(Qt.ItemDataRole.UserRole + 1):  # grayed out: a faded thumbnail too
                    icon = QIcon(icon.pixmap(self.bin.iconSize(), QIcon.Mode.Disabled))
                item.setIcon(icon)
        self.canvas.update()

    def _browse_clips(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        paths, _ = QFileDialog.getOpenFileNames(self, "Add clips", str(self.base().base_dir), VIDEO_FILTER)
        if paths:
            self.add_clips_cb(paths)
            self.refresh()

    def _remove_selected_clips(self) -> None:
        paths = [it.data(Qt.ItemDataRole.UserRole) for it in self.bin.selectedItems()]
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
            wrong = self._drop_misfits(shot_index, slot_index, paths)
            if wrong:
                self.status.setText(f"✕ {Path(wrong[0]).name} is vertical: it can't fill this panel (marked "
                                    "invalid). Use a tall panel, such as a triptych column, or another clip.")

    def _fill_scope(self) -> int | None:
        """The selected section, which Fill empty slots is limited to; None fills the whole project."""
        i = self.canvas.selected_section
        return i if self.tl is not None and i is not None and i < len(self.tl.sections) else None

    def _sync_fill_button(self) -> None:
        """Say on the Fill empty slots button whether it fills the selected section or the whole project."""
        i = self._fill_scope()
        how = ("matching vertical clips to tall slots and widescreen clips to wide ones")
        if i is None:
            self.fill_btn.setText("Fill empty slots")
            self.fill_btn.setToolTip(f"Put footage into every empty slot in the project, {how}. This pins every "
                                     "shot. Select a section first to fill only that section.")
            return
        name = self._built.sections[i].name or f"section {i + 1}"
        short = name if len(name) <= 18 else name[:17] + "…"
        self.fill_btn.setText(f"Fill empty slots in {short}")
        self.fill_btn.setToolTip(f"Put footage into the empty slots of the selected section ({name}) only, {how}. "
                                 "This pins that section's shots. Press Esc to deselect it and fill the whole "
                                 "project.")

    def fill_empty_slots(self) -> None:
        current = self.current()
        if not current.clips:
            self.status.setText("⚠ Add some clips first")
            return
        try:
            footage_tl = self._footage_timeline(current)
        except Exception as exc:
            self.status.setText(f"⚠ {exc}")
            return
        section = self._fill_scope()
        count = []
        self.apply(lambda p, tl: count.append(edit.autofill(p, footage_tl, section)))
        if count:
            where = "" if section is None else f" in {footage_tl.sections[section].name or f'section {section + 1}'}"
            self.status.setText(f"Filled {count[0]} slots{where}")

    def _toggle_footage(self, on: bool) -> None:
        self.base().animatic.use_clips = on
        self.refresh()

    # ------------------------------------------------------------ playback & tap tempo
    def seek(self, t: float) -> None:
        """Move the playhead to `t` and make it where Play starts from (until the next click)."""
        self.canvas.play_start.set(t)
        self.canvas.playhead = self.canvas.play_start.at
        self.canvas.update()
        if self.player is not None and self._loaded_media:
            self.player.setPosition(int((self._audio_start() + t) * 1000))

    def step(self, direction: int, unit: str = BEAT) -> None:
        """Arrow keys: move the playhead (and so where Play starts) to the next or previous beat, eighth or bar."""
        if self.tl is None:
            return
        t = step_from(self.canvas.playhead, direction, unit, self.tl.beats, self.tl.downbeats)
        self.seek(min(t, self.tl.duration))
        self._scroll_to(self.canvas.playhead)

    def _audio_start(self) -> float:
        """Where output time 0 is in the file being played (the song's trim, or 0 for a preview mix)."""
        if self._media_offset is not None:
            return self._media_offset
        return max(0.0, self.current().audio.start)

    def _footage_timeline(self, p: Project) -> Timeline:
        """The project resolved with footage in every slot (as the final render and auto-fill see it)."""
        assert self.analysis is not None
        return build_timeline(p, self.analysis.beats, self.analysis.duration, self.registry, footage=True,
                              catalog=ProbeCatalog())

    def _playback_source(self) -> tuple[str, float]:
        """The file to play and its offset: the song, or a mix with clip sound when any slot asks for it."""
        assert self.analysis is not None  # nothing plays before the song is analysed
        song = self.analysis.key[0]
        p = self.current()
        try:
            # Generated slots only get footage (and its sound) when resolved with it.
            return self._preview.source(song, p, lambda: self._built if p.animatic.use_clips else self._footage_timeline(p),
                                        busy=_wait_cursor)
        except Exception as exc:
            log.warning("Could not mix clip sound for playback: %s", exc)
            self.status.setText(f"⚠ Playing the song only: {exc}")
            return song, max(0.0, p.audio.start)

    def _playing(self) -> bool:
        return self.player is not None and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def toggle_play(self) -> None:
        if self.player is None or self.tl is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            self._timer.stop()
            self.play_btn.setText("▶ Play")
            return
        path, self._media_offset = self._playback_source()
        # Always from the start marker, not from where it last paused, so a passage can be replayed.
        self.canvas.playhead = self.canvas.play_start.play_from(self.tl.duration)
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
        if self._pending_seek is not None and status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            assert self.player is not None
            self.player.setPosition(self._pending_seek)
            self._pending_seek = None

    def _tick(self) -> None:
        assert self.player is not None  # the timer only runs while playing
        t = self.player.position() / 1000 - self._audio_start()
        if self.tl and t >= self.tl.duration:
            self.toggle_play()
            return
        self.canvas.playhead = max(0.0, t)
        self._tick_clock = time.monotonic()
        self.canvas.update()
        x = self.canvas.x_at(self.canvas.playhead)
        bar = self.scroll_area.horizontalScrollBar()
        view = self.scroll_area.viewport().width()
        if not bar.value() + 40 < x < bar.value() + view - 40:
            bar.setValue(int(x - 80))  # playback runs forward: page on with the playhead near the left

    def tap(self) -> None:
        if self.tl is None:
            return
        t = self.canvas.playhead
        if self._playing() and self._tick_clock is not None:  # the playhead only moves every 33 ms: add the time since
            t += min(0.1, time.monotonic() - self._tick_clock)
        if self._taps and (t - self._taps[-1] > 2.0 or t < self._taps[-1]):
            self._taps = []
        if not self._taps:
            self._tap_section = edit.section_at(self._built, t)
        self._taps.append(t)
        result = edit.tap_tempo(self._taps)
        if result is None:
            self.status.setText(f"Tap {len(self._taps)}… keep tapping on the beat")
            return
        tapped, beat = result
        assert self._tap_section is not None  # set by the first tap
        project = self.base()
        if len(self._taps) == 4:
            self.history.record(project)
        detected = self.analysis.beats if self.analysis is not None else np.array([])
        if project.beats.grid == STEADY:  # the song's tempo; the key beats set where the beats fall
            bpm = edit.refine_tapped_tempo(tapped, detected)
            project.beats.bpm = bpm
            self.refresh()
            how = "matched to the detected beats" if bpm != tapped else "as tapped"
            self.status.setText(f"Tapped {tapped:.1f} BPM: steady beats at {bpm:.2f} BPM ({how})")
            return
        sec = self._built.sections[self._tap_section]
        bpm = edit.refine_tapped_tempo(tapped, detected, sec.start, sec.end)
        edit.ensure_sections(project)
        project.sections[sec.spec_index].bpm, project.sections[sec.spec_index].first_beat = bpm, beat
        self.refresh()
        how = f" (matched to the detected {bpm:.2f})" if bpm != tapped else ""
        self.status.setText(f"Tapped {tapped:.1f} BPM{how} into '{project.sections[sec.spec_index].name}'")

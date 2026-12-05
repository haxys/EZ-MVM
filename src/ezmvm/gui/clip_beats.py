"""The "Mark beats" dialog: watch a clip and tap its visual beats (impacts) so they land on the music's beat.

Marking is by hand: play the clip (slowed down if you like) and press B at each impact, then fine-tune
by dragging markers or nudging them a frame at a time. Two assists, both optional:
* "Snap taps to motion": a tap made while watching comes a little late, so it is moved to the strongest
  moment of impact in the 0.25 s before it (if there is a clear one).
* "Suggest beats": adds the impacts the motion detector finds; delete the ones you don't want.

It is also where a clip is cut in two by hand ("Split here"), for a scene cut the scene splitter missed:
the same player, frame stepping and strip are what it takes to find the exact frame.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ezmvm.clip_analysis import MotionCurve, analyse_clip_cached
from ezmvm.clipsync import merge_beats
from ezmvm.choreography import Clip
from ezmvm.media import probe
from ezmvm.scenes import cut_clip

log = logging.getLogger(__name__)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    HAS_PLAYBACK = True
except Exception:  # pragma: no cover - Qt built without multimedia
    HAS_PLAYBACK = False

SPEEDS = {"1× speed": 1.0, "½× speed": 0.5, "¼× speed": 0.25}


class BeatStrip(QWidget):
    """The clip's length as a bar: trim shaded, motion curve, beat markers, playhead.

    Click to seek, drag a marker to move it, double-click to add one, right-click a marker to delete it.
    """

    seek = Signal(float)
    edited = Signal()       # beats changed (finished drag, add, delete)
    selected_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(70)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.duration = 1.0
        self.beats: list[float] = []
        self.selected: int | None = None
        self.playhead = 0.0
        self.trim: tuple[float, float | None] = (0.0, None)
        self.curve: MotionCurve | None = None
        self._drag: int | None = None
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)

    def x_at(self, t: float) -> float:
        return 8 + (self.width() - 16) * t / max(self.duration, 1e-6)

    def t_at(self, x: float) -> float:
        return max(0.0, min(self.duration, (x - 8) / max(1, self.width() - 16) * self.duration))

    def marker_at(self, x: float) -> int | None:
        best = None
        for i, b in enumerate(self.beats):
            d = abs(self.x_at(b) - x)
            if d <= 6 and (best is None or d < abs(self.x_at(self.beats[best]) - x)):
                best = i
        return best

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        p.fillRect(self.rect(), QColor("#1e1f24"))
        bar = QRectF(self.x_at(0), 18, self.x_at(self.duration) - self.x_at(0), h - 30)
        p.fillRect(bar, QColor("#2d2f36"))
        lo, hi = self.trim
        hi = self.duration if hi is None else hi
        shade = QColor(0, 0, 0, 120)
        if lo > 0:
            p.fillRect(QRectF(bar.left(), bar.top(), self.x_at(lo) - bar.left(), bar.height()), shade)
        if hi < self.duration:
            p.fillRect(QRectF(self.x_at(hi), bar.top(), bar.right() - self.x_at(hi), bar.height()), shade)
        if self.curve is not None and len(self.curve.times):
            top = max(1e-6, float(self.curve.strength.max()))
            path = QPainterPath()
            for k, (t, s) in enumerate(zip(self.curve.times, self.curve.strength)):
                pt = QPointF(self.x_at(float(t)), bar.bottom() - (bar.height() - 4) * float(s) / top)
                path.moveTo(pt) if k == 0 else path.lineTo(pt)
            p.setPen(QPen(QColor(120, 170, 255, 150), 1))
            p.drawPath(path)
        # Time ticks every second (every 5 s on long clips).
        step = 1 if self.duration <= 30 else 5
        p.setPen(QColor("#888"))
        for s in range(0, int(self.duration) + 1, step):
            p.drawLine(QPointF(self.x_at(s), 12), QPointF(self.x_at(s), 17))
            p.drawText(QPointF(self.x_at(s) + 2, 11), f"{s}s")
        for i, b in enumerate(self.beats):
            col = QColor("#ffcc33") if i == self.selected else QColor("#ff8a1f")
            p.setPen(QPen(col, 3 if i == self.selected else 2))
            p.drawLine(QPointF(self.x_at(b), bar.top()), QPointF(self.x_at(b), bar.bottom()))
            p.setBrush(col)
            tri = QPainterPath()
            tri.moveTo(self.x_at(b) - 5, bar.bottom() + 8)
            tri.lineTo(self.x_at(b) + 5, bar.bottom() + 8)
            tri.lineTo(self.x_at(b), bar.bottom() + 1)
            tri.closeSubpath()
            p.drawPath(tri)
        p.setPen(QPen(QColor("white"), 1.5))
        p.drawLine(QPointF(self.x_at(self.playhead), 12), QPointF(self.x_at(self.playhead), h - 2))

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        i = self.marker_at(e.position().x())
        self.selected = i
        self._drag = i
        self.selected_changed.emit()
        if i is None:
            self.seek.emit(self.t_at(e.position().x()))
        else:
            self.seek.emit(self.beats[i])
        self.update()

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.beats[self._drag] = round(self.t_at(e.position().x()), 3)
            self.seek.emit(self.beats[self._drag])  # show the frame under the marker
            self.update()
        else:
            self.setCursor(Qt.CursorShape.SizeHorCursor if self.marker_at(e.position().x()) is not None else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, _e) -> None:
        if self._drag is not None:
            moved = self.beats[self._drag]
            self.beats.sort()
            self.selected = self.beats.index(moved)
            self._drag = None
            self.edited.emit()
            self.update()

    def mouseDoubleClickEvent(self, e) -> None:
        if self.marker_at(e.position().x()) is None:
            t = round(self.t_at(e.position().x()), 3)
            self.beats = sorted(self.beats + [t])
            self.selected = self.beats.index(t)
            self.edited.emit()
            self.update()

    def contextMenuEvent(self, e) -> None:
        i = self.marker_at(e.pos().x())
        if i is None:
            return
        menu = QMenu(self)
        act = menu.addAction(f"Delete beat at {self.beats[i]:.2f}s")
        if menu.exec(e.globalPos()) is act:
            del self.beats[i]
            self.selected = None
            self.edited.emit()
            self.update()


class _Analyser(QObject):
    """Runs the motion detector on a background thread; `ready` fires on the GUI thread."""

    ready = Signal(str, object, object)  # path, MotionCurve, suggested beats
    failed = Signal(str, str)

    def request(self, path: str) -> None:
        def work():
            try:
                curve, beats = analyse_clip_cached(path)
                self.ready.emit(path, curve, beats)
            except Exception as exc:
                self.failed.emit(path, str(exc))
        threading.Thread(target=work, daemon=True).start()


class _Cutter(QObject):
    """Cuts a clip file on a background thread; `done` fires on the GUI thread."""

    done = Signal(int, float, object)  # clip index, cut time, list of new file paths
    failed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.cancel = threading.Event()

    def request(self, index: int, path: str, at: float) -> None:
        def work():
            try:
                files = cut_clip(path, [at], cancel=self.cancel)
            except Exception as exc:
                result = (self.failed, str(exc))
            else:
                result = (self.done, index, at, files)
            if not self.cancel.is_set():  # closed mid-cut: nothing is left to tell (or written)
                result[0].emit(*result[1:])
        threading.Thread(target=work, daemon=True).start()


class ClipBeatsDialog(QDialog):
    """Mark the visual beats of one or more clips. `clips()` returns them with the edited beats.

    With `on_split`, a clip can also be cut in two at the playhead: the new files are written next to it and
    `on_split(index, parts)` is called straight away (Cancel does not undo a cut), with the clip at `index`
    replaced by `parts` here too.
    """

    def __init__(self, parent: QWidget | None, clips: list[Clip], index: int, resolve: Callable[[str], Path],
                 on_split: Callable[[int, list[Clip]], None] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Mark visual beats · split clips")
        self.resize(900, 640)
        self._clips = [replace(c, beats=list(c.beats)) for c in clips]
        self.resolve = resolve
        self.index = -1
        self.fps = 30.0
        self.curves: dict[str, MotionCurve] = {}
        self.suggestions: dict[str, list[float]] = {}
        self._want_suggest: str | None = None
        self.analyser = _Analyser()
        self.analyser.ready.connect(self._analysed)
        self.analyser.failed.connect(lambda _p, msg: self._say(f"Motion analysis failed: {msg}"))
        self.on_split = on_split
        self.cutter = _Cutter()
        self.cutter.done.connect(self._cut_done)
        self.cutter.failed.connect(self._cut_failed)
        self.splitting = False

        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.RichText)
        self.player: QMediaPlayer | None = None
        self.video: QWidget
        if HAS_PLAYBACK:
            try:
                self.player = QMediaPlayer(self)
                self._audio = QAudioOutput(self)
                self.player.setAudioOutput(self._audio)
                self.video = QVideoWidget()
                self.player.setVideoOutput(self.video)
            except Exception as exc:  # pragma: no cover
                log.warning("Video playback unavailable: %s", exc)
                self.player = None
        if self.player is None:
            self.video = QLabel("Video playback is not available on this system.", alignment=Qt.AlignmentFlag.AlignCenter)
        self.video.setMinimumSize(480, 270)
        self.video.setStyleSheet("background: black; color: gray")
        self.video.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.strip = BeatStrip()
        self.strip.seek.connect(self.seek)
        self.strip.edited.connect(self._edited)
        self.strip.selected_changed.connect(self._update_status)

        self.prev_btn, self.next_btn = QToolButton(text="◀ Previous clip"), QToolButton(text="Next clip ▶")
        self.play_btn = QToolButton(text="▶ Play")
        back, fwd = QToolButton(text="◂ 1 frame"), QToolButton(text="1 frame ▸")
        self.speed = QComboBox()
        self.speed.addItems(list(SPEEDS))
        self.speed.setToolTip("Slow playback makes it much easier to tap exactly on the impact")
        mark = QPushButton("Mark beat (B)")
        delete = QPushButton("Delete (Del)")
        self.suggest_btn = QPushButton("Suggest beats")
        self.suggest_btn.setToolTip("Add the moments of impact the motion detector finds. Review them: "
                                    "delete what isn't a real beat.")
        clear = QPushButton("Clear")
        self.split_btn = QPushButton("✂ Split here (C)")
        self.split_btn.setToolTip("Cut this clip in two at the frame you're looking at, e.g. at a scene cut the "
                                  "scene splitter missed. Both parts are saved as new files next to it and take "
                                  "its place in the clip list (the original file is kept). Its marked beats go "
                                  "with the part they're in.")
        self.split_btn.setVisible(on_split is not None)
        self.snap = QCheckBox("Snap taps to motion")
        self.snap.setChecked(True)
        self.snap.setToolTip("Taps come a little late. Move each tap to the strongest impact in the "
                             "quarter second before it, when there is a clear one.")

        nav = QHBoxLayout()
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.title, 1)
        nav.addWidget(self.next_btn)
        controls = QHBoxLayout()
        for w in (self.play_btn, back, fwd, self.speed, mark, delete, self.suggest_btn, clear, self.snap,
                  self.split_btn):
            controls.addWidget(w)
        controls.addStretch(1)
        self.status = QLabel()
        help_text = QLabel("Space play/pause · B mark a beat at the playhead · ←/→ step one frame · "
                           "drag a marker to move it, double-click the strip to add, right-click to delete · "
                           ",/. nudge the selected marker one frame · PgUp/PgDn previous/next clip"
                           + (" · C split the clip here (the frame shown starts the second part)" if on_split else ""))
        help_text.setWordWrap(True)
        help_text.setStyleSheet("color: gray")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(nav)
        lay.addWidget(self.video, 1)
        lay.addWidget(self.strip)
        lay.addLayout(controls)
        lay.addWidget(self.status)
        lay.addWidget(help_text)
        lay.addWidget(buttons)

        self.prev_btn.clicked.connect(lambda: self.show_clip(self.index - 1))
        self.next_btn.clicked.connect(lambda: self.show_clip(self.index + 1))
        self.play_btn.clicked.connect(self.toggle_play)
        back.clicked.connect(lambda: self.step(-1))
        fwd.clicked.connect(lambda: self.step(1))
        self.speed.currentTextChanged.connect(self._set_speed)
        mark.clicked.connect(lambda: self.mark())
        delete.clicked.connect(self.delete_selected)
        self.suggest_btn.clicked.connect(lambda: self.suggest())
        clear.clicked.connect(self.clear)
        self.split_btn.clicked.connect(lambda: self.split())
        for key, fn in (("Space", self.toggle_play), ("B", lambda: self.mark()), ("Delete", self.delete_selected),
                        ("Backspace", self.delete_selected), ("Left", lambda: self.step(-1)),
                        ("Right", lambda: self.step(1)), (",", lambda: self.nudge(-1)), (".", lambda: self.nudge(1)),
                        ("PgUp", lambda: self.show_clip(self.index - 1)),
                        ("PgDown", lambda: self.show_clip(self.index + 1)), ("C", lambda: self.split())):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)
        for btn in self.findChildren(QPushButton) + self.findChildren(QToolButton):
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # keep Space for play/pause
        self._timer = QTimer(self, interval=30, timeout=self._tick)
        self.show_clip(index)

    # ------------------------------------------------------------------ clips
    def _say(self, text: str) -> None:
        self.status.setText(text)

    def clips(self) -> list[Clip]:
        self._store()
        return self._clips

    @property
    def path(self) -> str:
        return str(self.resolve(self._clips[self.index].path))

    def _store(self) -> None:
        if 0 <= self.index < len(self._clips):
            self._clips[self.index].beats = [round(b, 3) for b in sorted(self.strip.beats)]

    def show_clip(self, index: int) -> None:
        if not 0 <= index < len(self._clips) or index == self.index or self.splitting:
            return
        self._store()
        if self.player is not None:
            self.player.pause()
            self._timer.stop()
            self.play_btn.setText("▶ Play")
        self.index = index
        clip = self._clips[index]
        path = self.path
        try:
            info = probe(path)
            self.strip.duration = info.duration or 1.0
            self.fps = info.fps or 30.0
        except Exception as exc:
            self.strip.duration, self.fps = 1.0, 30.0
            self.status.setText(f"Can't read this clip: {exc}")
        self.strip.beats = list(clip.beats)
        self.strip.selected = None
        self.strip.trim = (clip.start, clip.end)
        self.strip.curve = self.curves.get(path)
        self.strip.playhead = clip.start
        self.title.setText(f"<b>{Path(clip.path).name}</b> &nbsp; (clip {index + 1} of {len(self._clips)})")
        self.prev_btn.setEnabled(index > 0)
        self.next_btn.setEnabled(index < len(self._clips) - 1)
        if self.player is not None:
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.setPlaybackRate(SPEEDS[self.speed.currentText()])
            self.player.setPosition(int(clip.start * 1000))
        if path not in self.curves:
            self.analyser.request(path)
        self.strip.update()
        self._update_status()

    def _analysed(self, path: str, curve: MotionCurve, beats: list[float]) -> None:
        self.curves[path] = curve
        self.suggestions[path] = beats
        if path == self.path:
            self.strip.curve = curve
            self.strip.update()
        if self._want_suggest == path:
            self._want_suggest = None
            self._apply_suggestions(path)

    # ------------------------------------------------------------------ playback
    def seek(self, t: float) -> None:
        self.strip.playhead = t
        self.strip.update()
        if self.player is not None:
            self.player.setPosition(int(round(t * 1000)))

    def position(self) -> float:
        return self.strip.playhead

    def toggle_play(self) -> None:
        if self.player is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            self._timer.stop()
            self.play_btn.setText("▶ Play")
        else:
            if self.strip.playhead >= self.strip.duration - 0.05:
                self.seek(self._clips[self.index].start)
            self.player.play()
            self._timer.start()
            self.play_btn.setText("❚❚ Pause")

    def _set_speed(self, text: str) -> None:
        if self.player is not None:
            self.player.setPlaybackRate(SPEEDS[text])

    def _tick(self) -> None:
        assert self.player is not None  # the timer only runs while playing
        self.strip.playhead = self.player.position() / 1000
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self._timer.stop()
            self.play_btn.setText("▶ Play")
        self.strip.update()

    def step(self, frames: int) -> None:
        if self.player is not None and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.toggle_play()
        t = max(0.0, min(self.strip.duration, self.strip.playhead + frames / self.fps))
        self.seek(t)

    # ------------------------------------------------------------------ editing
    def mark(self, t: float | None = None) -> float:
        """Add a beat at `t` (default: the playhead), snapped to motion if enabled. Returns the time used."""
        if t is None:
            if self.player is not None and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.strip.playhead = self.player.position() / 1000
            t = self.strip.playhead
        curve = self.curves.get(self.path)
        if self.snap.isChecked() and curve is not None:
            t = curve.snap(t)
        t = round(t, 3)
        if any(abs(b - t) < 0.5 / self.fps for b in self.strip.beats):
            return t  # already marked on this frame
        self.strip.beats = sorted(self.strip.beats + [t])
        self.strip.selected = self.strip.beats.index(t)
        self._edited()
        return t

    def delete_selected(self) -> None:
        i = self.strip.selected
        if i is None:
            return
        del self.strip.beats[i]
        self.strip.selected = None
        self._edited()

    def nudge(self, frames: int) -> None:
        i = self.strip.selected
        if i is None:
            return
        t = round(max(0.0, min(self.strip.duration, self.strip.beats[i] + frames / self.fps)), 3)
        self.strip.beats[i] = t
        self.strip.beats.sort()
        self.strip.selected = self.strip.beats.index(t)
        self.seek(t)
        self._edited()

    def clear(self) -> None:
        self.strip.beats, self.strip.selected = [], None
        self._edited()

    def suggest(self, wait: bool = False) -> None:
        """Add the detector's suggestions to this clip (runs the analysis first if needed)."""
        path = self.path
        if path in self.suggestions:
            self._apply_suggestions(path)
        elif wait:
            curve, beats = analyse_clip_cached(path)
            self._analysed(path, curve, beats)
            self._apply_suggestions(path)
        else:
            self._want_suggest = path
            self.status.setText("Analysing motion…")

    def _apply_suggestions(self, path: str) -> None:
        if path != self.path:
            return
        before = len(self.strip.beats)
        self.strip.beats = merge_beats(self.strip.beats, self.suggestions.get(path, []))
        added = len(self.strip.beats) - before
        self._edited()
        self.status.setText(f"Added {added} suggested beat{'s' if added != 1 else ''}. "
                            "Delete any that aren't real impacts." if added else "No clear impacts found.")

    def _edited(self) -> None:
        self._store()
        self.strip.update()
        self._update_status()

    def _update_status(self) -> None:
        n = len(self.strip.beats)
        sel = self.strip.selected
        text = f"{n} beat{'s' if n != 1 else ''} marked"
        if sel is not None and sel < n:
            text += f" · selected {self.strip.beats[sel]:.3f}s"
        self.status.setText(text)

    # ------------------------------------------------------------------ splitting
    def split_point(self) -> float:
        """The playhead, on the start of the frame it shows."""
        return round(round(self.strip.playhead * self.fps) / self.fps, 3)

    def split(self, wait: bool = False) -> bool:
        """Cut the current clip in two at the playhead (in the background unless `wait`). Returns if it started."""
        if self.on_split is None or self.splitting:
            return False
        if self.player is not None and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.toggle_play()
        at = self.split_point()
        if at < 1 / self.fps or at > self.strip.duration - 1 / self.fps:
            self.status.setText("Move the playhead to where the clip should be cut (not its very start or end).")
            return False
        self._store()
        self._set_splitting(True)
        self.status.setText(f"Splitting {Path(self._clips[self.index].path).name} at {at:.3f}s…")
        if wait:
            try:
                self._cut_done(self.index, at, cut_clip(self.path, [at]))
            except Exception as exc:
                self._cut_failed(str(exc))
        else:
            self.cutter.request(self.index, self.path, at)
        return True

    def _set_splitting(self, on: bool) -> None:
        self.splitting = on
        for w in (self.split_btn, self.prev_btn, self.next_btn):
            w.setEnabled(not on)
        if not on:
            self.prev_btn.setEnabled(self.index > 0)
            self.next_btn.setEnabled(self.index < len(self._clips) - 1)

    def _cut_done(self, index: int, at: float, files: list) -> None:
        self._set_splitting(False)
        clip = self._clips[index]
        folder = Path(clip.path).parent  # keep the list's relative/absolute style
        parts = clip.parts([at], [str(folder / Path(f).name) for f in files])
        self._clips[index:index + 1] = parts
        if self.on_split is not None:
            self.on_split(index, parts)
        self.index = -1  # the strip still shows the old clip: don't store it over a part
        self.show_clip(index + 1)  # carry on from the cut, in case there's another one further on
        self.status.setText(f"Split into {', '.join(Path(p.path).name for p in parts)}. "
                            "Now showing the second part.")

    def _cut_failed(self, msg: str) -> None:
        self._set_splitting(False)
        self.status.setText(f"Couldn't split the clip: {msg}")

    def done(self, r: int) -> None:
        self.cutter.cancel.set()  # stops a cut still running; its unfinished parts are deleted
        if self.player is not None:
            self.player.stop()
        self._timer.stop()
        super().done(r)

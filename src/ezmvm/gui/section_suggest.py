"""'Suggest sections' dialog: the GUI face of `ezmvm sections` (same core, ezmvm.song.suggest_song_sections).

The song is analysed when the dialog opens and again whenever a setting changes; Apply hands the suggestions
back to the timeline editor, which replaces the project's sections with them (one undo step). Boundaries can
then be dragged, and sections renamed, split or deleted, as usual.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ezmvm.app import SUGGESTION_COLUMNS, suggestion_rows
from ezmvm.song import SectionOptions, SuggestedSection
from ezmvm.timeline import SECTION_COLORS


class SectionSuggestDialog(QDialog):
    """Tune and run auto sections, review the result, Apply or Cancel. `suggestions` holds what was shown."""

    def __init__(self, parent, analyse: Callable[[SectionOptions], list[SuggestedSection]], pinned: int = 0,
                 run: bool = True) -> None:
        super().__init__(parent)
        self.setWindowTitle("Suggest sections")
        self.resize(620, 520)
        self.analyse = analyse
        self.suggestions: list[SuggestedSection] = []
        defaults = SectionOptions()

        intro = QLabel("Finds where the music changes and snaps each change to a phrase. Sections that sound "
                       "alike share a letter (A1, B1, A2...), and each gets an energy level relative to the rest "
                       "of the song. Labels are letters, not verse or chorus: those can't be told apart reliably.")
        intro.setWordWrap(True)
        self.phrase = QComboBox(objectName="phrase")
        self.phrase.addItem("4 bars", 4)
        self.phrase.addItem("8 bars", 8)
        self.phrase.setCurrentIndex(self.phrase.findData(defaults.phrase))
        self.phrase.setToolTip("Boundaries land on the bar lines of 4- or 8-bar phrases")
        self.min_bars = QSpinBox(minimum=1, maximum=64, value=defaults.min_bars, objectName="min_bars")
        self.min_bars.setSuffix(" bars")
        self.min_bars.setToolTip("No section is shorter than this")
        self.sensitivity = QDoubleSpinBox(minimum=0, maximum=1, singleStep=0.1, decimals=2,
                                          value=defaults.sensitivity, objectName="sensitivity")
        self.sensitivity.setToolTip("Higher finds more (and smaller) changes")
        self.similarity = QDoubleSpinBox(minimum=0, maximum=1, singleStep=0.05, decimals=2,
                                         value=defaults.similarity, objectName="similarity")
        self.similarity.setToolTip("How alike two sections must sound to share a letter. Higher gives more letters.")
        for w in (self.min_bars, self.sensitivity, self.similarity):
            w.setKeyboardTracking(False)
        form = QFormLayout()
        form.addRow("Snap to phrases of", self.phrase)
        form.addRow("Shortest section", self.min_bars)
        form.addRow("Sensitivity", self.sensitivity)
        form.addRow("Repeat similarity", self.similarity)
        self.again = QPushButton("Find sections")

        self.table = QTableWidget(0, len(SUGGESTION_COLUMNS), objectName="suggestions")
        self.table.setHorizontalHeaderLabels(list(SUGGESTION_COLUMNS))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.status = QLabel(objectName="status")
        self.status.setWordWrap(True)
        warn = QLabel(f"⚠ Applying replaces the current sections and drops their {pinned} pinned shot(s). "
                      "Their tempo, layout, transitions, effects and variety settings carry over. Undo brings "
                      "everything back." if pinned else
                      "Applying replaces the current sections. Their tempo, layout, transitions, effects and "
                      "variety settings carry over, and Undo brings them back.")
        warn.setWordWrap(True)
        self.style_box = QCheckBox("Style each section with a preset for its energy", objectName="style_sections",
                                   checked=True)
        self.style_box.setToolTip("Low-energy sections get slower cuts and single panels, high-energy ones fast "
                                  "cuts, triptychs and pulses. Repeats (A1, A2...) share a preset with different "
                                  "clips. Change a group's preset later in the section's settings.")
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        self.apply_btn = self.buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_btn.setEnabled(False)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addWidget(self.again, alignment=Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.status)
        lay.addWidget(warn)
        lay.addWidget(self.style_box)
        lay.addWidget(self.buttons)

        self.again.clicked.connect(self.run)
        self.phrase.currentIndexChanged.connect(lambda _i: self.run())
        for spin in (self.min_bars, self.sensitivity, self.similarity):
            spin.valueChanged.connect(lambda _v: self.run())
        self.apply_btn.clicked.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        if run:
            self.run()

    @property
    def style_sections(self) -> bool:
        """Apply section style presets along with the sections (read by the timeline editor)."""
        return self.style_box.isChecked()

    def options(self) -> SectionOptions:
        return SectionOptions(phrase=int(self.phrase.currentData()), min_bars=self.min_bars.value(),
                              sensitivity=self.sensitivity.value(), similarity=self.similarity.value())

    def run(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.suggestions = self.analyse(self.options())
            error = ""
        except Exception as exc:
            self.suggestions, error = [], str(exc)
        finally:
            QApplication.restoreOverrideCursor()
        self._show(error)

    def _show(self, error: str = "") -> None:
        rows = suggestion_rows(self.suggestions)
        self.table.setRowCount(len(rows))
        colors: dict[str, str] = {}
        for r, (s, row) in enumerate(zip(self.suggestions, rows)):
            color = None
            if s.group is not None:
                color = colors.setdefault(s.group, SECTION_COLORS[len(colors) % len(SECTION_COLORS)])
            for c, text in enumerate(row):
                item = QTableWidgetItem(text)
                if color and c == 2:
                    item.setForeground(QColor(color))
                self.table.setItem(r, c, item)
        groups = sorted({s.group for s in self.suggestions if s.group})
        self.apply_btn.setEnabled(bool(self.suggestions))
        if error:
            self.status.setText(f"⚠ {error}")
        else:
            self.status.setText(f"{len(self.suggestions)} sections, {len(groups)} kinds ({', '.join(groups)}).")

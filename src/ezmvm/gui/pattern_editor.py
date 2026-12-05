"""Patterns dialog: browse, edit and save the patterns "Varied layouts" fills gaps with, and pick which
ones this project may use.

Built-ins are read-only (Duplicate one to change it). A pattern is saved either to your library, shared
by every project, or to this project only. Ticked patterns are this project's pool; all ticked = any.
"""

from __future__ import annotations

import copy

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ezmvm import patterns as pt
from ezmvm.choreography import Pattern, PatternStep, Project
from ezmvm.plugins import Registry

ROLE_COLORS = ["#e57373", "#64b5f6", "#81c784", "#ffb74d", "#ba68c8", "#4dd0e1", "#f06292", "#aed581"]
AUTO = "(auto)"


def parse_roles(text: str) -> list[str]:
    """'A, B, C' or 'A B C' -> ['A', 'B', 'C']; '-' or an empty entry means a new clip."""
    parts = [p.strip() for p in text.replace(",", " ").split()]
    return ["" if p == "-" else p for p in parts]


def format_roles(roles: list[str]) -> str:
    return ", ".join(r or "-" for r in roles)


class PatternPreview(QWidget):
    """The pattern as a strip of frames, one per step, widths in proportion to bars. Each panel shows its
    clip role; a role keeps its color, so carried-over clips are easy to follow."""

    def __init__(self, registry: Registry) -> None:
        super().__init__()
        self.registry = registry
        self.pattern: Pattern | None = None
        self.setMinimumHeight(90)

    def set_pattern(self, pattern: Pattern | None) -> None:
        self.pattern = pattern
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), self.palette().window())
        pat = self.pattern
        if not pat or not pat.steps:
            return
        total = sum(max(st.bars, 0.01) for st in pat.steps)
        h = self.height() - 20
        x = 0.0
        colors: dict[str, QColor] = {}
        fresh = 0
        for st in pat.steps:
            w = (self.width() - 4 * len(pat.steps)) * max(st.bars, 0.01) / total
            try:
                layout = self.registry.create("layouts", st.layout)
                panels = layout.panels(1920, 1080)
            except Exception:
                p.fillRect(QRectF(x, 0, w, h), QColor("#d32f2f"))
                x += w + 4
                continue
            for pn in panels:
                role = st.roles[pn.slot] if pn.slot < len(st.roles) and st.roles[pn.slot] else ""
                if not role:
                    fresh += 1
                    role = f"_{fresh}"
                if role not in colors:
                    colors[role] = QColor(ROLE_COLORS[len(colors) % len(ROLE_COLORS)])
                r = QRectF(x + pn.x / 1920 * w, pn.y / 1080 * h, pn.w / 1920 * w, pn.h / 1080 * h)
                p.fillRect(r, colors[role])
                p.setPen(QPen(QColor("#222"), 1))
                p.drawRect(r)
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, "new" if role.startswith("_") else role)
            p.setPen(self.palette().windowText().color())
            p.drawText(QRectF(x, h + 2, w, 16), Qt.AlignmentFlag.AlignCenter, f"{st.bars:g} bar{'s' if st.bars != 1 else ''}")
            x += w + 4


class PatternsDialog(QDialog):
    """Edits copies; nothing is written until OK. Afterwards read `project_patterns`, `pool` and call
    `save_library()` (the app does both)."""

    def __init__(self, project: Project, registry: Registry, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Patterns")
        self.resize(1000, 620)
        self.registry = registry
        self.builtins = {p.name: p for p in pt.builtin_patterns()}
        self.library = [copy.deepcopy(p) for p in pt.load_library()]
        self.project_patterns = [copy.deepcopy(p) for p in project.patterns]
        self.pool: list[str] | None = list(project.variety.patterns) if project.variety.patterns else None
        self._loading = False
        self._current: tuple[str, int] | None = None  # (source, index) of the pattern being edited

        self.list = QListWidget(objectName="pattern_list")
        self.list.currentRowChanged.connect(self._select)
        self.list.itemChanged.connect(self._pool_changed)
        new_btn, dup_btn, del_btn = QPushButton("New"), QPushButton("Duplicate"), QPushButton("Delete")
        new_btn.clicked.connect(self._new)
        dup_btn.clicked.connect(self._duplicate)
        del_btn.clicked.connect(self._delete)
        self.del_btn = del_btn
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("Ticked = this project may use it (all ticked = any)."))
        ll.addWidget(self.list, 1)
        row = QHBoxLayout()
        for b in (new_btn, dup_btn, del_btn):
            row.addWidget(b)
        ll.addLayout(row)

        self.name = QLineEdit(objectName="pattern_name")
        self.desc = QLineEdit()
        self.weight = QDoubleSpinBox(minimum=0, maximum=20, singleStep=0.25, decimals=2)
        self.weight.setToolTip("How often auto-fill picks it, relative to the others (0 = never).")
        self.where = QComboBox(objectName="pattern_where")
        self.where.addItem("My library (all projects)", "library")
        self.where.addItem("This project only", "project")
        self.steps = QTableWidget(0, 4, objectName="pattern_steps")
        self.steps.setHorizontalHeaderLabels(["Layout", "Bars", "Clip roles (per slot)", "Transition after"])
        self.steps.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.steps.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.steps.setToolTip("Roles name a clip per slot, in the layout's slot order (e.g. left, center, "
                              "right). A role that was on screen in the step before carries over; a new "
                              "letter is a new clip; '-' or nothing is a new clip too.")
        add, rm, up, down = QPushButton("Add step"), QPushButton("Remove step"), QPushButton("Up"), QPushButton("Down")
        add.clicked.connect(self._add_step)
        rm.clicked.connect(self._remove_step)
        up.clicked.connect(lambda: self._move_step(-1))
        down.clicked.connect(lambda: self._move_step(1))
        self.preview = PatternPreview(registry)
        self.problems = QLabel(objectName="pattern_problems")
        self.problems.setWordWrap(True)
        self.problems.setStyleSheet("color: #d32f2f")
        self.readonly = QLabel("Built-in pattern: Duplicate it to make your own version.")
        self.readonly.setStyleSheet("color: #888")

        right = QWidget()
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Description", self.desc)
        form.addRow("Weight", self.weight)
        form.addRow("Saved in", self.where)
        rl = QVBoxLayout(right)
        rl.addWidget(self.readonly)
        rl.addLayout(form)
        rl.addWidget(self.steps, 1)
        srow = QHBoxLayout()
        for b in (add, rm, up, down):
            srow.addWidget(b)
        srow.addStretch(1)
        rl.addLayout(srow)
        rl.addWidget(self.preview)
        rl.addWidget(self.problems)
        self.editors = [self.name, self.desc, self.weight, self.where, self.steps, add, rm, up, down]

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([320, 680])
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)
        lay.addWidget(buttons)

        self.name.editingFinished.connect(self._rename)
        self.desc.textEdited.connect(lambda t: self._edit(lambda p: setattr(p, "description", t)))
        self.weight.valueChanged.connect(lambda v: self._edit(lambda p: setattr(p, "weight", v)))
        self.where.activated.connect(self._move_to)
        self.steps.itemChanged.connect(lambda _i: self._steps_edited())
        self._refresh_list()

    # ------------------------------------------------------------------ data
    def _entries(self) -> list[tuple[str, int, Pattern]]:
        """What the list shows: project patterns, then library, then built-ins, each name once."""
        out, seen = [], set()
        for source, pats in (("project", self.project_patterns), ("library", self.library),
                             ("built-in", list(self.builtins.values()))):
            for k, p in enumerate(pats):
                if p.name not in seen:
                    seen.add(p.name)
                    out.append((source, k, p))
        return out

    @property
    def _source(self) -> str | None:
        """Where the pattern being edited lives: "project", "library" or "built-in" (None: none selected)."""
        return self._current[0] if self._current else None

    def _pattern(self) -> Pattern | None:
        if self._current is None:
            return None
        source, k = self._current
        return {"project": self.project_patterns, "library": self.library}.get(source, list(self.builtins.values()))[k]

    def _refresh_list(self, select: str | None = None) -> None:
        self._loading = True
        cur = select
        if not cur:  # only look up the current pattern when needed: its index may be stale by now
            shown = self._pattern()
            cur = shown.name if shown else None
        self.list.clear()
        row = 0
        for n, (source, _k, p) in enumerate(self._entries()):
            item = QListWidgetItem(f"{p.name}   [{source}]")
            item.setData(Qt.ItemDataRole.UserRole, p.name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if self.pool is None or p.name in self.pool else Qt.CheckState.Unchecked)
            self.list.addItem(item)
            if p.name == cur:
                row = n
        self._loading = False
        self.list.setCurrentRow(row)
        self._select(row)

    def _select(self, row: int) -> None:
        if self._loading or row < 0:
            return
        entries = self._entries()
        if row >= len(entries):
            return
        source, k, p = entries[row]
        self._current = (source, k)
        self._loading = True
        editable = source != "built-in"
        for w in self.editors:
            w.setEnabled(editable)
        self.readonly.setVisible(not editable)
        self.del_btn.setEnabled(editable)
        self.name.setText(p.name)
        self.desc.setText(p.description)
        self.weight.setValue(p.weight)
        self.where.setCurrentIndex(max(0, self.where.findData(source)))
        self.steps.setRowCount(0)
        for st in p.steps:
            self._append_row(st)
        self._loading = False
        self._show_state(p)

    def _append_row(self, st: PatternStep) -> None:
        r = self.steps.rowCount()
        self.steps.insertRow(r)
        layout = QComboBox()
        layout.addItems(self.registry.names("layouts"))
        layout.setCurrentText(st.layout)
        layout.currentTextChanged.connect(lambda _t: self._steps_edited())
        bars = QDoubleSpinBox(minimum=0.25, maximum=16, singleStep=0.25, decimals=2)
        bars.setValue(st.bars)
        bars.valueChanged.connect(lambda _v: self._steps_edited())
        trans = QComboBox()
        trans.addItem(AUTO)
        trans.addItems(self.registry.names("transitions"))
        trans.setCurrentText(st.transition or AUTO)
        trans.currentTextChanged.connect(lambda _t: self._steps_edited())
        self.steps.setCellWidget(r, 0, layout)
        self.steps.setCellWidget(r, 1, bars)
        self.steps.setItem(r, 2, QTableWidgetItem(format_roles(st.roles)))
        self.steps.setCellWidget(r, 3, trans)

    def _read_steps(self) -> list[PatternStep]:
        out = []
        for r in range(self.steps.rowCount()):
            layout = self.steps.cellWidget(r, 0).currentText()
            bars = round(self.steps.cellWidget(r, 1).value(), 4)
            item = self.steps.item(r, 2)
            roles = parse_roles(item.text() if item else "")
            while roles and not roles[-1]:
                roles.pop()
            trans = self.steps.cellWidget(r, 3).currentText()
            out.append(PatternStep(layout, bars, roles, None if trans == AUTO else trans))
        return out

    def _show_state(self, p: Pattern) -> None:
        self.preview.set_pattern(p)
        self.problems.setText("\n".join(pt.check(p, self.registry)))

    # ------------------------------------------------------------------ edits
    def _edit(self, fn) -> None:
        p = self._pattern()
        if self._loading or p is None or self._source == "built-in":
            return
        fn(p)
        self._show_state(p)

    def _steps_edited(self) -> None:
        self._edit(lambda p: setattr(p, "steps", self._read_steps()))

    def _rename(self) -> None:
        p = self._pattern()
        new = self.name.text().strip()
        if self._loading or p is None or self._source == "built-in" or not new or new == p.name:
            return
        if new in {q.name for _s, _k, q in self._entries()}:
            self.problems.setText(f"There's already a pattern called '{new}'.")
            self.name.setText(p.name)
            return
        if self.pool is not None and p.name in self.pool:
            self.pool = [new if n == p.name else n for n in self.pool]
        p.name = new
        self._refresh_list(new)

    def _unique(self, base: str) -> str:
        names = {q.name for _s, _k, q in self._entries()}
        name, n = base, 2
        while name in names:
            name, n = f"{base} {n}", n + 1
        return name

    def _new(self) -> None:
        p = Pattern(self._unique("My pattern"), [PatternStep("single", 1.0)])
        self.library.append(p)
        self._add_to_pool(p.name)
        self._refresh_list(p.name)

    def _duplicate(self) -> None:
        src = self._pattern()
        if src is None:
            return
        p = copy.deepcopy(src)
        p.name = self._unique(f"{src.name} copy")
        target = self.project_patterns if self._source == "project" else self.library
        target.append(p)
        self._add_to_pool(p.name)
        self._refresh_list(p.name)

    def _delete(self) -> None:
        p = self._pattern()
        if p is None or self._source == "built-in":
            return
        assert self._current is not None  # a pattern is selected
        source, k = self._current
        (self.project_patterns if source == "project" else self.library).pop(k)
        if self.pool is not None and p.name in self.pool and p.name not in {q.name for _s, _k, q in self._entries()}:
            self.pool.remove(p.name)
        self._current = None
        self._refresh_list()

    def _move_to(self, _index: int) -> None:
        p = self._pattern()
        where = self.where.currentData()
        if p is None or self._loading or where == self._source or self._source == "built-in":
            return
        assert self._current is not None  # a pattern is selected
        source, k = self._current
        (self.project_patterns if source == "project" else self.library).pop(k)
        (self.project_patterns if where == "project" else self.library).append(p)
        self._refresh_list(p.name)

    def _add_step(self) -> None:
        p = self._pattern()
        if p is None or self._source == "built-in":
            return
        last = p.steps[-1] if p.steps else PatternStep("single", 1.0)
        self._loading = True
        self._append_row(PatternStep(last.layout, last.bars, list(last.roles)))
        self._loading = False
        self._steps_edited()

    def _remove_step(self) -> None:
        r = self.steps.currentRow()
        if r < 0 or self.steps.rowCount() <= 1:
            return
        self.steps.removeRow(r)
        self._steps_edited()

    def _move_step(self, delta: int) -> None:
        p = self._pattern()
        r = self.steps.currentRow()
        if p is None or r < 0 or not 0 <= r + delta < len(p.steps):
            return
        p.steps[r], p.steps[r + delta] = p.steps[r + delta], p.steps[r]
        self._select(self.list.currentRow())
        self.steps.selectRow(r + delta)

    # ------------------------------------------------------------------ pool
    def _add_to_pool(self, name: str) -> None:
        if self.pool is not None:
            self.pool.append(name)

    def _pool_changed(self, _item) -> None:
        if self._loading:
            return
        ticked = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                  if self.list.item(i).checkState() == Qt.CheckState.Checked]
        self.pool = None if len(ticked) == self.list.count() else ticked

    # ------------------------------------------------------------------ results
    def problems_found(self) -> list[str]:
        out = []
        for p in self.library + self.project_patterns:
            out += pt.check(p, self.registry)
        return out

    def save_library(self) -> None:
        pt.save_library(self.library)

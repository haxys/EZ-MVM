"""Small widgets and constants shared by the main window and the editors (no window imports another)."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ezmvm.app import collect_media, filter_exts
from ezmvm.choreography import Clip


VIDEO_FILTER = "Video (*.mp4 *.mkv *.mov *.webm *.avi *.m4v);;All files (*)"
AUDIO_FILTER = "Audio (*.mp3 *.wav *.flac *.ogg *.m4a *.aac *.opus);;All files (*)"
IMAGE_FILTER = "Images (*.png *.svg *.webp *.jpg *.jpeg);;All files (*)"
INTRO_FILTER = ("Video or image (*.mp4 *.mkv *.mov *.webm *.avi *.m4v *.png *.svg *.webp *.jpg *.jpeg);;"
                "All files (*)")
PROJECT_FILTER = "EZ-MVM project (*.toml)"
DROP_STYLE = "border: 2px dashed palette(highlight);"


def local_paths(mime) -> list[str]:
    return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()] if mime.hasUrls() else []


class DropLineEdit(QLineEdit):
    """A line edit that takes one dropped file with a wanted extension (instead of pasting its file:// URL)."""

    def __init__(self, exts: set[str]) -> None:
        super().__init__()
        self.exts = exts

    def _wanted(self, event) -> str | None:
        files, _ = collect_media(local_paths(event.mimeData())[:1], self.exts)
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
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)  # external file drops are handled below
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def _drop_row(self, pos) -> int | None:
        item = self.itemAt(pos)
        if item is None:
            return None
        row = self.row(item)
        return row + 1 if pos.y() > self.visualItemRect(item).center().y() else row

    def dragEnterEvent(self, event) -> None:
        if local_paths(event.mimeData()):
            event.acceptProposedAction()
            self.setStyleSheet(DROP_STYLE)
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if local_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:
        self.setStyleSheet("")
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self.setStyleSheet("")
        paths = local_paths(event.mimeData())
        if not paths:
            super().dropEvent(event)
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.on_drop(paths, self._drop_row(event.position().toPoint()))

    # The items carry the Clip itself, so trims and marked beats the list doesn't show are kept.
    @staticmethod
    def _show(item: QListWidgetItem, clip: Clip) -> None:
        n = len(clip.beats)
        item.setText(clip.path + (f"    ♪ {n} beat{'s' if n != 1 else ''}" if n else ""))
        item.setData(Qt.ItemDataRole.UserRole, clip)

    def _item(self, clip: Clip) -> QListWidgetItem:
        item = QListWidgetItem()
        self._show(item, clip)
        return item

    def clips(self) -> list[Clip]:
        return [self.clip_at(i) for i in range(self.count())]

    def clip_at(self, row: int) -> Clip:
        return self.item(row).data(Qt.ItemDataRole.UserRole)

    def set_clips(self, clips: list[Clip]) -> None:
        self.clear()
        for c in clips:
            self.addItem(self._item(c))

    def set_clip(self, row: int, clip: Clip) -> None:
        self._show(self.item(row), clip)

    def insert_clips(self, clips: list[Clip], row: int | None = None) -> None:
        """Insert at `row` (None: at the end)."""
        for i, c in enumerate(clips):
            if row is None:
                self.addItem(self._item(c))
            else:
                self.insertItem(row + i, self._item(c))

    def remove_rows(self, rows) -> None:
        for r in sorted(rows, reverse=True):
            self.takeItem(r)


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


class FolderPicker(QWidget):
    """A folder path with a Browse button."""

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


class FlowLayout(QLayout):
    """Lays items out left to right and wraps them onto the next line when the width runs out."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 12) -> None:
        super().__init__(parent)
        self._items: list = []
        self._gap = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _arrange(self, rect: QRect, move: bool) -> int:
        """Place the items (when `move`), each line's items centred vertically; return the height used."""
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        lines: list[list] = [[]]
        x = area.x()
        for item in self._items:
            if item.isEmpty():
                continue
            w = item.sizeHint().width()
            if lines[-1] and x + w > area.right() + 1:
                lines.append([])
                x = area.x()
            lines[-1].append(item)
            x += w + self._gap
        y = area.y()
        for line in lines:
            height = max((i.sizeHint().height() for i in line), default=0)
            x = area.x()
            for item in line:
                hint = item.sizeHint()
                if move:
                    item.setGeometry(QRect(QPoint(x, y + (height - hint.height()) // 2), hint))
                x += hint.width() + self._gap
            y += height + self._gap // 2
        return y - self._gap // 2 - rect.y() + m.bottom()

def field(label: str, *widgets: QWidget) -> QWidget:
    """A label and its control(s) kept together on one line, for a FlowLayout."""
    w = QWidget()
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 0, 0)
    lab = QLabel(label)
    lab.setBuddy(widgets[0])
    row.addWidget(lab)
    for x in widgets:
        row.addWidget(x)
    return w


def flow(*widgets: QWidget) -> FlowLayout:
    lay = FlowLayout()
    for w in widgets:
        lay.addWidget(w)
    return lay


class Columns(QWidget):
    """Puts its widgets side by side in as many equal columns as fit (each at least `min_width` wide), wrapping the
    rest onto further rows, so a wide window doesn't stack everything in one tall column."""

    def __init__(self, widgets: list[QWidget], min_width: int = 420) -> None:
        super().__init__()
        self._widgets, self._min_width, self._cols = widgets, min_width, 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._place(1)

    def _place(self, cols: int) -> None:
        if cols == self._cols:
            return
        for w in self._widgets:
            self._grid.removeWidget(w)
        for c in range(len(self._widgets)):
            self._grid.setColumnStretch(c, 1 if c < cols else 0)
        for i, w in enumerate(self._widgets):
            self._grid.addWidget(w, i // cols, i % cols, Qt.AlignmentFlag.AlignTop)
        self._cols = cols

    def resizeEvent(self, event) -> None:
        self._place(max(1, min(len(self._widgets), event.size().width() // self._min_width)))
        super().resizeEvent(event)


def scrolling(widget: QWidget) -> QScrollArea:
    """`widget` in a frameless scroll area, so a short window scrolls it instead of squashing (and clipping) it."""
    area = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
    area.setWidget(widget)
    return area


class CollapsibleBox(QFrame):
    """A framed group with a clickable header (arrow + title) that hides or shows its body.

    Put the contents in `body`. `toggled(expanded)` fires when the user clicks the header.
    """

    toggled = Signal(bool)

    def __init__(self, title: str, expanded: bool = True) -> None:
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)  # never grow past contents
        self._title = title
        self.header = QToolButton()
        self.header.setCheckable(True)
        self.header.setAutoRaise(True)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setStyleSheet("QToolButton { font-weight: bold; border: none; }")
        self.header.setToolTip("Click to collapse or expand")
        self.set_title(title)
        self.body = QWidget()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 4)
        lay.setSpacing(2)
        lay.addWidget(self.header)
        lay.addWidget(self.body)
        self.set_expanded(expanded)
        self.header.toggled.connect(self._clicked)

    def _clicked(self, on: bool) -> None:
        self._show(on)
        self.toggled.emit(on)

    def _show(self, on: bool) -> None:
        self.header.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(on)

    def set_expanded(self, on: bool) -> None:
        """Set the state without emitting `toggled` (for restoring a remembered state)."""
        self.header.blockSignals(True)
        self.header.setChecked(on)
        self.header.blockSignals(False)
        self._show(on)

    def is_expanded(self) -> bool:
        return self.header.isChecked()

    def title(self) -> str:
        return self._title

    def set_title(self, title: str, extra: str = "") -> None:
        """`extra` is shown after the title, e.g. a summary that matters most while the box is collapsed."""
        self._title = title
        self.header.setText(f"{title}  {extra}" if extra else title)

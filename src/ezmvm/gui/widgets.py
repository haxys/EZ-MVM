"""Small widgets and constants shared by the main window and the editors (no window imports another)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QWidget)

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

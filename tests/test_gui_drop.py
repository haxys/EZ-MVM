"""Dropping files and folders from the desktop onto the clip list and the song field."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, tmp_path):
    from ezmvm.gui.app import MainWindow

    w = MainWindow()
    w.base_dir = tmp_path
    yield w
    w.close()


def touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def drop(widget, paths, pos=QPointF(5, 5)):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    ev = QDropEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    widget.dropEvent(ev)
    return ev


def clip_names(w):
    return [os.path.basename(w.clip_at(i).path) for i in range(w.clip_list.count())]


def test_collect_media_expands_folders(tmp_path):
    from ezmvm.gui.app import collect_media

    a, b = touch(tmp_path / "f" / "B.MP4"), touch(tmp_path / "f" / "sub" / "a.mkv")
    touch(tmp_path / "f" / "notes.txt")
    pdf = touch(tmp_path / "x.pdf")
    got, skipped = collect_media([str(tmp_path / "f"), str(pdf)], {".mp4", ".mkv"})
    assert got == [str(a), str(b)]
    assert skipped == [str(pdf)]  # stray files inside a dropped folder aren't reported


def test_drop_files_and_folder_onto_clip_list(window, tmp_path):
    one = touch(tmp_path / "one.mp4")
    folder = tmp_path / "scenes"
    touch(folder / "s2.mov"), touch(folder / "s1.mov"), touch(folder / "thumbs.db")
    readme = touch(tmp_path / "readme.txt")

    ev = drop(window.clip_list, [one, folder, readme])
    assert ev.isAccepted()
    assert clip_names(window) == ["one.mp4", "s1.mov", "s2.mov"]
    assert "Added 3 clips" in window.status.text() and "readme.txt" in window.status.text()

    # Dropping the same clips again adds nothing; a new one lands where it was dropped (the top row).
    zero = touch(tmp_path / "zero.webm")
    drop(window.clip_list, [one, zero])
    assert clip_names(window) == ["zero.webm", "one.mp4", "s1.mov", "s2.mov"]
    assert "1 already in the list" in window.status.text()

    # Dropped clips are saved with the project like any other.
    assert [os.path.basename(c.path) for c in window.project_from_widgets().clips][0] == "zero.webm"


def test_drop_audio_onto_song_field(window, tmp_path):
    song = touch(tmp_path / "song.flac")
    edit = window.media.audio_pick.edit
    drop(edit, [touch(tmp_path / "clip.mp4")])
    assert window.media.audio_pick.text() == ""  # a video isn't a song
    drop(edit, [song])
    assert window.media.audio_pick.text() == str(song)

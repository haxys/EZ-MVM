"""Save / Save As in the GUI: Save reuses the project's file, Save As always asks."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from ezmvm.storage import load_project, save_project  # noqa: E402
from ezmvm.config import Project  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def dialog(monkeypatch):
    """Stand-in for the save dialog that records each time it is shown."""
    calls, answers = [], []

    def fake(*args, **kwargs):
        calls.append(args)
        return (answers.pop(0) if answers else ""), ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", staticmethod(fake))
    return calls, answers


@pytest.fixture
def window(app):
    from ezmvm.gui.app import MainWindow

    w = MainWindow()
    yield w
    w.close()


def test_new_project_asks_once_then_reuses_file(window, dialog, tmp_path):
    calls, answers = dialog
    assert window.windowTitle().startswith("Untitled")
    target = tmp_path / "mine.toml"
    answers.append(str(target))
    assert window.save_project()
    assert len(calls) == 1 and target.exists()
    assert window.windowTitle().startswith("mine.toml") and not window.isWindowModified()

    window.edit.every.setValue(window.edit.every.value() + 1)
    window._check_modified()
    assert window.isWindowModified()
    assert window.save_project()
    assert len(calls) == 1  # no second prompt
    assert load_project(target).beats.every == window.edit.every.value()
    assert not window.isWindowModified()


def test_opened_project_saves_back_to_its_file(window, dialog, tmp_path):
    calls, answers = dialog
    path = tmp_path / "opened.toml"
    save_project(Project(), path)
    window.open_project(str(path))
    assert window.windowTitle().startswith("opened.toml")
    window.edit.min_shot.setValue(1.5)
    assert window.save_project()
    assert calls == [] and load_project(path).beats.min_shot == 1.5

    # Save As still asks, and later saves go to the new file.
    other = tmp_path / "copy.toml"
    answers.append(str(other))
    assert window.save_project_as()
    assert len(calls) == 1 and window.project_path == other
    window.edit.min_shot.setValue(2.0)
    window.save_project()
    assert load_project(other).beats.min_shot == 2.0 and load_project(path).beats.min_shot == 1.5


def test_cancelled_save_as_keeps_current_file(window, dialog, tmp_path):
    path = tmp_path / "keep.toml"
    save_project(Project(), path)
    window.open_project(str(path))
    assert not window.save_project_as()  # dialog cancelled
    assert window.project_path == path


def test_shuffle_seed_round_trip_and_reshuffle(window, tmp_path):
    path = tmp_path / "seeded.toml"
    p = Project()
    p.sequencer.seed = 42
    save_project(p, path)
    window.open_project(str(path))
    assert window.edit.seq_seed.value() == 42
    window.findChild(QtWidgets.QPushButton, "reshuffle").click()
    assert window.edit.seq_seed.value() != 42
    assert window.project_from_widgets().sequencer.seed == window.edit.seq_seed.value()


def test_wild_card_keeps_toggle_values(window, tmp_path):
    path = tmp_path / "wild.toml"
    p = Project()
    p.variety.lengths = True
    save_project(p, path)
    window.open_project(str(path))
    boxes = window.edit.variety_boxes
    assert boxes["lengths"].isChecked() and not boxes["swing"].isChecked()
    window.edit.wild_box.setChecked(True)
    assert not boxes["lengths"].isEnabled() and not window.edit.sequencer.isEnabled()
    assert boxes["swing"].isEnabled()  # Wild Card doesn't decide swing
    out = window.project_from_widgets().variety
    assert out.wild and out.lengths and not out.swing  # saved toggles unchanged

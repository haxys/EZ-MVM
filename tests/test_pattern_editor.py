"""The Patterns dialog: browse, edit, save to the library or the project, and pick the pool."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6 import QtCore  # noqa: E402

from ezmvm.storage import save_project  # noqa: E402
from ezmvm import patterns as pt  # noqa: E402
from ezmvm.config import Project, SectionSpec  # noqa: E402
from ezmvm.gui.pattern_editor import format_roles, parse_roles  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    path = tmp_path / "lib" / "patterns.toml"
    monkeypatch.setenv("EZMVM_PATTERNS", str(path))
    return path


@pytest.fixture
def window(app, media, tmp_path):
    from ezmvm.gui.app import MainWindow

    p = Project(base_dir=media)
    p.audio.path = str(media / "song.wav")
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0)]
    save_project(p, tmp_path / "p.toml")
    w = MainWindow()
    w.open_project(str(tmp_path / "p.toml"))
    yield w
    w.close()


def dialog(window):
    from ezmvm.gui.pattern_editor import PatternsDialog
    return PatternsDialog(window._loaded, window.registry, window)


def row_of(dlg, name):
    for i in range(dlg.list.count()):
        if dlg.list.item(i).data(QtCore.Qt.UserRole) == name:
            return i
    raise KeyError(name)


def test_roles_text():
    assert parse_roles("A, B C") == ["A", "B", "C"]
    assert parse_roles("A - C") == ["A", "", "C"]
    assert format_roles(["A", "", "C"]) == "A, -, C"


def test_builtins_are_read_only_and_duplicate_makes_an_editable_copy(window, library):
    dlg = dialog(window)
    dlg.list.setCurrentRow(row_of(dlg, "Triptych"))
    assert not dlg.name.isEnabled()
    dlg._duplicate()
    assert dlg.name.text() == "Triptych copy" and dlg.name.isEnabled()
    dlg.weight.setValue(4)
    assert window.edit_patterns(dialog=dlg)
    saved = {p.name: p for p in pt.load_library()}
    assert saved["Triptych copy"].weight == 4 and library.exists()


def test_new_pattern_steps_roles_and_project_save(window):
    dlg = dialog(window)
    dlg._new()
    dlg.name.setText("Hold and drop")
    dlg._rename()
    dlg.steps.cellWidget(0, 0).setCurrentText("triptych")
    dlg.steps.item(0, 2).setText("A, B, C")
    dlg._add_step()
    dlg.steps.item(1, 2).setText("D, B, C")
    dlg.steps.cellWidget(0, 3).setCurrentText("panel_drop")
    p = dlg._pattern()
    assert [s.roles for s in p.steps] == [["A", "B", "C"], ["D", "B", "C"]]
    assert p.steps[0].transition == "panel_drop" and dlg.problems.text() == ""
    dlg.where.setCurrentIndex(dlg.where.findData("project"))
    dlg._move_to(0)
    assert window.edit_patterns(dialog=dlg)
    assert [q.name for q in window._loaded.patterns] == ["Hold and drop"]
    assert "Hold and drop" not in {q.name for q in pt.load_library()}
    assert window.isWindowModified()


def test_problems_show(window):
    dlg = dialog(window)
    dlg._new()
    dlg.steps.item(0, 2).setText("A, B")  # two roles for a one-slot layout
    assert "roles" in dlg.problems.text()


def test_unticking_sets_the_pool(window):
    dlg = dialog(window)
    assert dlg.pool is None
    from PySide6.QtCore import Qt
    dlg.list.item(row_of(dlg, "Quick cuts")).setCheckState(Qt.Unchecked)
    assert dlg.pool is not None and "Quick cuts" not in dlg.pool and "Triptych" in dlg.pool
    window.edit_patterns(dialog=dlg)
    assert "Quick cuts" not in window._loaded.variety.patterns


def test_section_pattern_pool(window):
    from PySide6.QtCore import Qt

    window.tabs.setCurrentWidget(window.timeline)
    ed = window.timeline
    ed.select_section(0)
    lst = ed.inspector.s_patterns
    item = next(lst.item(i) for i in range(lst.count()) if lst.item(i).text() == "Triptych")
    item.setCheckState(Qt.Checked)
    assert window._loaded.sections[0].variety.patterns == ["Triptych"]

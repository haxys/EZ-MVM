"""Every project setting survives a trip through the main window: load it into the widgets, read it back.

This is the safety net for refactoring the main window's tabs. A few differences are lossless rewrites of the
same setting (listed in `_normalised`); anything else is a setting the GUI drops on save."""

import copy
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from ezmvm.storage import load_project, project_to_dict  # noqa: E402

ROOT = Path(__file__).parent.parent
PROJECTS = sorted((ROOT / "tests" / "goldens" / "projects").glob("*.toml")) + sorted((ROOT / "examples").glob("*.toml"))
WATERMARK_DEFAULTS = {"position": "bottom-right", "opacity": 0.6, "scale": 0.12}


def _normalised(d: dict) -> dict:
    d = copy.deepcopy(d)
    seq = d.setdefault("sequencer", {})
    if not seq.get("seed"):
        seq["seed"] = 0  # no seed means seed 0 (autofill.seeding); the GUI writes the 0
    for o in d.get("overlays", []):
        if o.get("type") == "watermark":  # the GUI writes the watermark's defaults out
            for k, v in WATERMARK_DEFAULTS.items():
                o.setdefault(k, v)
    return d


@pytest.fixture(scope="module")
def window():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from ezmvm.gui.app import MainWindow
    w = MainWindow()
    yield w
    w.close()
    del app


@pytest.mark.parametrize("path", PROJECTS, ids=lambda p: p.name)
def test_project_survives_the_main_window(window, path):
    project = load_project(path)
    window.load_into_widgets(project)
    assert _normalised(project_to_dict(window.project_from_widgets())) == _normalised(project_to_dict(project))

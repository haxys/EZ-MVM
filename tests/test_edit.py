import numpy as np
import pytest

from ezmvm import edit
from ezmvm.config import Project, SectionSpec
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline

REG = default_registry()
DUR = 16.0


def resolve(p):
    return build_timeline(p, np.array([]), DUR, REG, footage=False)


@pytest.fixture
def project(tmp_path):
    p = Project(base_dir=tmp_path)
    p.beats.min_shot = 0.25
    p.transitions.pool = ["fade", "cut"]
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0)]
    return p


def test_add_move_remove_section(project):
    i = edit.add_section(project, resolve(project), 8.0)
    assert i == 1 and project.sections[1].start == 8.0 and project.sections[1].bpm == 120
    assert edit.move_section_start(project, 1, 30.0, DUR) == DUR - edit.MIN_SECTION  # clamped
    edit.move_section_start(project, 1, 6.0, DUR)
    assert [s.start for s in resolve(project).sections] == [0.0, 6.0]
    with pytest.raises(ValueError):
        edit.add_section(project, resolve(project), 6.2)  # too close to a boundary
    edit.remove_section(project, 1)
    assert len(project.sections) == 1
    with pytest.raises(ValueError):
        edit.remove_section(project, 0)


def test_pin_shot_freezes_what_is_shown(project):
    before = resolve(project)
    sec_i, shot_i = edit.pin_shot(project, before, 2)
    assert (sec_i, shot_i) == (0, 2)
    assert [s.beats for s in project.sections[0].shots] == [4, 4, 4]
    after = resolve(project)
    assert [(s.start, s.end, s.transition) for s in after.shots] == \
           [(s.start, s.end, s.transition) for s in before.shots]
    # Now an edit to the pinned shot sticks.
    project.sections[0].shots[2].layout = "triptych"
    edit.set_slot(project.sections[0].shots[2], 1, label="tiktok B")
    shot = resolve(project).shots[2]
    assert shot.layout == "triptych" and shot.slots[1].label == "tiktok B"
    edit.unpin_shots_from(project, 0, 1)
    assert len(project.sections[0].shots) == 1


def test_tap_tempo():
    taps = [1.0 + 0.5 * i + (0.01 if i % 2 else -0.01) for i in range(8)]
    bpm, beat = edit.tap_tempo(taps)
    assert abs(bpm - 120) < 1.5 and abs(beat - 4.5) < 0.03
    assert edit.tap_tempo([1.0, 1.5]) is None


def test_history_undo_redo(project):
    h = edit.History()
    h.record(project)
    edit.add_section(project, resolve(project), 8.0)
    assert len(project.sections) == 2
    assert h.undo(project) and len(project.sections) == 1
    assert h.redo(project) and len(project.sections) == 2
    assert not h.redo(project)

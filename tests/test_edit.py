import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm import edit
from ezmvm.config import Project, SectionSpec
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline

REG = default_registry()
DUR = 16.0


def resolve(p):
    return build_timeline(p, np.array([]), DUR, REG, footage=False, catalog=ProbeCatalog())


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


def test_split_shot_at_nearest_downbeat(project):
    project.sections[0].every = 8  # 4 s shots: 0-4, 4-8, ... with a downbeat (bar start) at 2, 6, ...
    tl = resolve(project)
    assert (tl.shots[1].start, tl.shots[1].end) == (4.0, 8.0)
    t, kind = edit.split_shot(project, tl, 1, 5.4)
    assert (t, kind) == (6.0, "downbeat")
    after = resolve(project)
    assert [(s.start, s.end) for s in after.shots[:4]] == [(0.0, 4.0), (4.0, 6.0), (6.0, 8.0), (8.0, 12.0)]
    first, second = project.sections[0].shots[1:3]
    assert (first.beats, first.transition) == (4, "cut")
    assert second.beats == 4 and [s.follow for s in second.slots] == ["main"]
    assert after.shots[2].slots[0].follows == 0  # the second half carries on the first half's clip


def test_split_shot_falls_back_to_nearest_beat(project):
    tl = resolve(project)  # 2 s shots = one bar each: no downbeat strictly inside
    assert edit.split_point(project, tl, 1, 2.8) == (3.0, "beat")
    edit.split_shot(project, tl, 1, 2.8)
    assert [(s.start, s.end) for s in resolve(project).shots[1:3]] == [(2.0, 3.0), (3.0, 4.0)]
    # Shots after the split stay where they were.
    assert resolve(project).shots[3].start == 4.0


def test_split_last_shot_keeps_running_to_section_end(project):
    tl = resolve(project)
    last = len(tl.shots) - 1
    edit.split_shot(project, tl, last, DUR - 0.6)
    after = resolve(project)
    assert after.shots[-1].end == DUR and after.shots[-2].end == DUR - 0.5


def test_split_needs_a_beat_inside(project):
    project.sections[0].every = 1  # 0.5 s shots: no beat strictly inside
    with pytest.raises(ValueError):
        edit.split_shot(project, resolve(project), 1, 0.7)


def test_clear_slot(project, tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"")
    (tmp_path / "b.mp4").write_bytes(b"")
    project.sections[0].layout = "triptych"
    tl = resolve(project)
    edit.assign_clips(project, tl, 1, 0, [str(tmp_path / "a.mp4"), str(tmp_path / "b.mp4")])
    edit.set_slot(project.sections[0].shots[1], 0, label="hero", audio=True)
    edit.clear_slot(project, resolve(project), 1, 0)
    slots = project.sections[0].shots[1].slots
    assert slots[0].clip is None and slots[0].label == "hero" and slots[0].audio
    assert slots[1].clip == "b.mp4"
    edit.clear_slot(project, resolve(project), 1)
    assert all(s.clip is None for s in project.sections[0].shots[1].slots)


def test_pinning_keeps_pattern_follows(project):
    project.sections[0].layout = "triptych"
    project.sections[0].pattern = "alternate"
    before = resolve(project)
    edit.pin_shot(project, before, 2)
    after = resolve(project)
    assert [[s.follows for s in sh.slots] for sh in after.shots[:3]] == \
           [[s.follows for s in sh.slots] for sh in before.shots[:3]]


def test_footage_needed(project):
    tl = resolve(project)
    shot = tl.shots[1]
    assert edit.footage_needed(tl, 1) == pytest.approx(shot.end - shot.start + shot.transition_duration)


def test_remove_shot_grows_the_previous_one(project):
    tl = resolve(project)  # 2 s shots
    assert edit.remove_shot(project, tl, 2) == 1
    after = resolve(project)
    assert [(s.start, s.end) for s in after.shots[:3]] == [(0.0, 2.0), (2.0, 6.0), (6.0, 8.0)]
    assert after.duration == DUR and after.shots[-1].end == DUR


def test_remove_first_shot_grows_the_next_one(project):
    project.sections.append(SectionSpec("Chorus", 8.0, bpm=120, first_beat=0.0, layout="triptych"))
    tl = resolve(project)
    k = next(i for i, s in enumerate(tl.shots) if s.section == 1)
    assert edit.remove_shot(project, tl, k) == k
    after = resolve(project)
    assert (after.shots[k].start, after.shots[k].end, after.shots[k].layout) == (8.0, 12.0, "triptych")
    assert after.shots[k - 1].end == 8.0  # the previous section is untouched


def test_remove_last_shot_of_section(project):
    tl = resolve(project)
    edit.remove_shot(project, tl, len(tl.shots) - 1)
    after = resolve(project)
    assert after.shots[-1].start == DUR - 4.0 and after.shots[-1].end == DUR


def test_remove_only_shot_in_section_is_refused(project):
    project.sections[0].every = 64
    with pytest.raises(ValueError):
        edit.remove_shot(project, resolve(project), 0)


def test_remove_shot_keeps_follows_consistent(project):
    project.sections[0].layout = "triptych"
    project.sections[0].pattern = "alternate"
    tl = resolve(project)
    edit.pin_shot(project, tl, 4)
    # In a pattern, shot 3 continues shot 2, which continues shot 1: after removing shot 2 it continues
    # shot 1 directly, the same clips.
    edit.remove_shot(project, resolve(project), 2)
    after = resolve(project)
    assert [s.follows for s in after.shots[2].slots] == [s.follows for s in tl.shots[3].slots]
    assert [s.follow for s in project.sections[0].shots[2].slots] == [s.follow for s in tl.shots[3].slots]
    # Shot 1 a single and shot 2 a fresh triptych: shot 3 can't continue triptych slots of a single.
    project.sections[0].shots[1].layout = "single"
    project.sections[0].shots[2].slots = []
    edit.remove_shot(project, resolve(project), 2)
    assert all(s.follows is None for s in resolve(project).shots[2].slots)
    # Removing the section's first shot: the grown shot can't follow anything.
    edit.remove_shot(project, resolve(project), 0)
    assert all(s.follow is None for s in project.sections[0].shots[0].slots)

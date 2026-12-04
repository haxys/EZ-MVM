import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm.storage import load_project, project_from_dict, save_project
from ezmvm import edit
from ezmvm.config import Project, SectionSpec, ShotSpec
from ezmvm.grid import BeatGrid, Meter, format_beats, parse_meter, tidy
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline

REG = default_registry()
DUR = 16.0


def resolve(p):
    return build_timeline(p, np.array([]), DUR, REG, footage=False, catalog=ProbeCatalog())


@pytest.fixture
def project(tmp_path):
    p = Project(base_dir=tmp_path)
    p.beats.min_shot = 0.1
    p.transitions.pool = ["cut"]
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0)]  # beats every 0.5 s
    return p


def test_parse_meter():
    assert parse_meter("3/4") == Meter(3, 4) and parse_meter(" 6 / 8 ") == Meter(6, 8)
    assert parse_meter(None) == Meter(4, 4)
    assert (Meter(4, 4).beats_per_bar, Meter(3, 4).beats_per_bar, Meter(7, 8).beats_per_bar) == (4, 3, 7)
    # Compound meters count dotted-quarter beats that split in three.
    assert (Meter(6, 8).beats_per_bar, Meter(6, 8).division) == (2, 3)
    assert (Meter(12, 8).beats_per_bar, Meter(3, 8).beats_per_bar) == (4, 3)
    for bad in ("4", "4/3", "x/4", "0/4"):
        with pytest.raises(ValueError):
            parse_meter(bad)


def test_grid_positions_and_ticks():
    g = BeatGrid([1.0, 1.5, 2.0, 3.0])  # tempo slows for the last beat
    assert g.position(1.25) == 0.5 and g.position(2.5) == 2.5
    assert g.time_at(2.25) == 2.25 and g.time_at(1.75) == 1.875
    assert g.time_at(-1) == 0.5 and g.time_at(4) == 4.0  # extrapolated at the nearest tempo
    assert list(g.ticks(2)) == [1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]
    assert list(g.ticks(4, lo=2.0, hi=2.6)) == [2.0, 2.25, 2.5]
    assert g.snap(1.3, 4) == 1.25 and g.snap(1.3) == 1.5
    # A shot starting between beats counts from the beat before; on a quarter beat, from there.
    assert g.anchor(1.06) == 0 and g.anchor(0.2) == -1 and g.anchor(1.47) == 1
    assert g.anchor(1.375) == 0.75 and g.count(1.375, 2.0) == 1.25


def test_tidy_and_format():
    assert tidy(2.0000001) == 2 and isinstance(tidy(2.0000001), int)
    assert tidy(1.3333) == 1.3333 and tidy(0.249) == 0.25
    assert [format_beats(b) for b in (2, 2.5, 0.25, 1.3333, 3.75)] == ["2", "2½", "¼", "1⅓", "3¾"]


def test_fractional_shot_lengths(project):
    project.sections[0].shots = [ShotSpec(beats=1.5), ShotSpec(beats=0.25), ShotSpec(beats=2.25)]
    tl = resolve(project)
    assert [(s.start, s.end) for s in tl.shots[:3]] == [(0.0, 0.75), (0.75, 0.875), (0.875, 2.0)]
    assert [edit._beats_in(tl, k) for k in range(3)] == [1.5, 0.25, 2.25]
    # Generated shots carry on from the next whole beat's count (every = 4 beats).
    assert tl.shots[3].start == 2.0 and tl.shots[3].end == 4.0


def test_pinning_and_removing_keep_fractions(project):
    project.sections[0].shots = [ShotSpec(beats=2.5), ShotSpec(beats=1.5)]
    tl = resolve(project)
    edit.pin_shot(project, tl, 3)
    assert [s.beats for s in project.sections[0].shots] == [2.5, 1.5, 4, 4]
    assert [(s.start, s.end) for s in resolve(project).shots] == [(s.start, s.end) for s in tl.shots]
    edit.remove_shot(project, resolve(project), 1)
    assert project.sections[0].shots[0].beats == 4 and resolve(project).shots[0].end == 2.0


def test_time_signature_sets_downbeats(project):
    tl = resolve(project)
    assert list(tl.sections[0].downbeats[:3]) == [0.0, 2.0, 4.0]  # 4/4 by default
    project.beats.time_signature = "3/4"
    assert list(resolve(project).sections[0].downbeats[:3]) == [0.0, 1.5, 3.0]
    # A section can set its own; others keep the project's.
    project.sections.append(SectionSpec("Bridge", 8.0, bpm=120, first_beat=8.0, time_signature="6/8"))
    tl = resolve(project)
    assert str(tl.sections[0].meter) == "3/4" and str(tl.sections[1].meter) == "6/8"
    assert list(tl.sections[1].downbeats[:3]) == [8.0, 9.0, 10.0]  # two dotted-quarter beats a bar
    assert list(tl.downbeats[:2]) == [0.0, 1.5]


def test_split_at_downbeat_follows_time_signature(project):
    project.beats.time_signature = "3/4"
    project.sections[0].every = 8  # 0-4 s, 4-8 s ...; bars start at 0, 1.5, 3, 4.5, 6
    tl = resolve(project)
    assert edit.split_point(project, tl, 1, 5.0) == (4.5, "downbeat")


def test_split_on_the_grid(project):
    tl = resolve(project)  # 2 s shots
    assert edit.split_point(project, tl, 1, 2.6, snap=4) == (2.625, "¼ beat")
    assert edit.split_point(project, tl, 1, 2.6, snap=2) == (2.5, "½ beat")
    edit.split_shot(project, tl, 1, 2.6, snap=4)
    after = resolve(project)
    assert [(s.start, s.end) for s in after.shots[1:4]] == [(2.0, 2.625), (2.625, 4.0), (4.0, 6.0)]
    assert [s.beats for s in project.sections[0].shots[1:3]] == [1.25, 2.75]


def test_old_beats_per_bar_setting_migrates(tmp_path):
    p = project_from_dict({"clip_sync": {"beats_per_bar": 3}}, tmp_path)
    assert p.beats.time_signature == "3/4"
    assert project_from_dict({"clip_sync": {"beats_per_bar": 0}}, tmp_path).beats.time_signature == "1/4"
    p.sections = [SectionSpec("A", 0.0, time_signature="6/8")]
    p.sections[0].shots = [ShotSpec(beats=2.5)]
    p.beats.subdivision = 4
    save_project(p, tmp_path / "p.toml")
    back = load_project(tmp_path / "p.toml")
    assert (back.beats.time_signature, back.beats.subdivision) == ("3/4", 4)
    assert back.sections[0].time_signature == "6/8" and back.sections[0].shots[0].beats == 2.5


def test_validate_meter_and_subdivision(tmp_path):
    p = Project(base_dir=tmp_path)
    p.beats.time_signature, p.beats.subdivision = "4/5", 5
    p.sections = [SectionSpec("A", 0.0, time_signature="waltz", shots=[ShotSpec(beats=0)])]
    problems = " ".join(p.validate(animatic=True))
    assert "'4/5'" in problems and "'waltz'" in problems and "subdivision" in problems
    assert "more than 0 beats" in problems

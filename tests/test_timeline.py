import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm.config import Clip, Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline, choose_cuts, section_grid

REG = default_registry()


def test_choose_cuts_every_n_with_min_shot():
    beats = np.arange(0.5, 10, 0.5)
    assert choose_cuts(beats[3:], 0.0, 10.0, every=4, offset=0, min_shot=1.0) == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]
    assert choose_cuts(beats, 0.0, 10.0, every=1, offset=0, min_shot=2.0) == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]


def test_auto_mode_transitions_cover_overlap(media):
    p = Project(base_dir=media, clips=[Clip("a.mp4"), Clip("b.mp4")])
    p.transitions.pool = ["fade", "cut"]
    p.transitions.unit, p.transitions.duration = "seconds", 0.4
    tl = build_timeline(p, np.arange(0.5, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())
    assert tl.shots[0].start == 0 and tl.shots[-1].end == 8.0
    for s in tl.shots[:-1]:
        assert s.transition_duration == (0.0 if s.transition == "cut" else 0.4)
        assert all(sl.clip is not None for sl in s.slots)  # footage came from the sequencer
    assert tl.shots[-1].transition is None


def test_bpm_grid_is_phased_to_detected_beats():
    spec = SectionSpec("x", 0.0, bpm=120)
    grid = section_grid(spec, 4.0, 6.0, detected=np.array([0.1, 0.6, 1.1, 4.1, 4.6]))
    assert np.allclose(grid, [4.1, 4.6, 5.1, 5.6])


def test_sections_explicit_shots_then_generated(tmp_path):
    p = Project(base_dir=tmp_path)
    p.transitions.pool = ["cut"]
    p.beats.min_shot = 0.25
    p.sections = [
        SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0, shots=[
            ShotSpec(beats=4, slots=[SlotSpec(label="hero")], transition="fade"),
            ShotSpec(beats=2, layout="triptych"),
        ]),
        SectionSpec("Chorus", 8.0, bpm=240, first_beat=8.0, every=2, layout="triptych_mirror"),
    ]
    tl = build_timeline(p, np.array([]), 12.0, REG, footage=False, catalog=ProbeCatalog())
    verse = [s for s in tl.shots if s.section == 0]
    chorus = [s for s in tl.shots if s.section == 1]
    assert [(s.start, s.end) for s in verse[:2]] == [(0.0, 2.0), (2.0, 3.0)]
    assert verse[0].slots[0].label == "hero" and verse[0].transition == "fade"
    assert len(verse[1].slots) == 3 and verse[1].layout == "triptych"
    assert verse[-1].end == 8.0 and chorus[0].start == 8.0
    assert all(s.layout == "triptych_mirror" and len(s.slots) == 2 for s in chorus)
    assert np.allclose(np.diff([s.start for s in chorus]), 0.5)  # 2 beats at 240 BPM
    assert all(sl.clip is None for s in tl.shots for sl in s.slots)  # animatic: placeholders only


def test_unknown_layout_fails_early(tmp_path):
    p = Project(base_dir=tmp_path, sections=[SectionSpec("A", 0.0, bpm=120, layout="hexagon")])
    with pytest.raises(LookupError, match="hexagon"):
        build_timeline(p, np.array([]), 4.0, REG, footage=False, catalog=ProbeCatalog())


def test_layout_changes_get_layout_transitions(tmp_path):
    def project(layout_change=None):
        p = Project(base_dir=tmp_path)
        p.beats.min_shot = 0.25
        p.transitions.pool, p.transitions.unit = ["fade"], "seconds"
        p.transitions.layout_change = layout_change
        p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
            ShotSpec(beats=4, layout="single"), ShotSpec(beats=4, layout="triptych"),
            ShotSpec(beats=4, layout="triptych"), ShotSpec(beats=4, layout="single"),
            ShotSpec(beats=4, layout="split")])]
        return build_timeline(p, np.array([]), 10.0, REG, footage=False, catalog=ProbeCatalog())

    names = [s.transition for s in project().shots[:-1]]
    assert names == ["columns_in", "fade", "center_expand", "split_close"]
    assert project().shots[0].transition_duration == 0.6
    assert [s.transition for s in project(["fadewhite"]).shots[:-1]] == ["fadewhite", "fade", "fadewhite", "fadewhite"]
    assert [s.transition for s in project([]).shots[:-1]] == ["fade"] * 4

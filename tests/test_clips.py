import pytest
import numpy as np

from ezmvm.media import ProbeCatalog
from ezmvm import edit
from ezmvm.config import Clip, Project, SectionSpec
from ezmvm.media import probe
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline

REG = default_registry()


def test_probe_orientation_and_rotation(media):
    assert probe(media / "a.mp4").orientation == "horizontal"
    assert probe(media / "tall.mp4").orientation == "vertical"
    rot = probe(media / "wide_rot.mp4")
    assert rot.rotation in (90, 270) and rot.orientation == "vertical"


def _project(media):
    p = Project(base_dir=media, clips=[Clip("a.mp4"), Clip("tall.mp4")])
    p.beats.min_shot = 0.25
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0, layout="single"),
                  SectionSpec("Chorus", 4.0, bpm=120, first_beat=4.0, layout="triptych")]
    return p


def test_footage_matches_slot_shape(media):
    tl = build_timeline(_project(media), np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog())
    for shot in tl.shots:
        names = [s.clip.name for s in shot.slots]
        if shot.layout == "single":
            assert names == ["a.mp4"]
        else:  # the vertical clip fills a tall column; it can't fill every one at once, so a.mp4 takes one
            assert "tall.mp4" in names and "a.mp4" in names, (shot.layout, names)


def test_assign_and_autofill(media):
    p = _project(media)
    tl = build_timeline(p, np.array([]), 8.0, REG, footage=False, catalog=ProbeCatalog())
    k = next(i for i, s in enumerate(tl.shots) if s.layout == "triptych")
    edit.assign_clips(p, tl, k, 1, [str(media / "tall.mp4"), str(media / "a.mp4")])
    shot = build_timeline(p, np.array([]), 8.0, REG, footage=False, catalog=ProbeCatalog()).shots[k]
    assert [s.clip.name if s.clip else None for s in shot.slots] == [None, "tall.mp4", "a.mp4"]
    assert p.sections[1].shots[-1].slots[1].clip == "tall.mp4"  # stored relative to the project

    footage_tl = build_timeline(p, np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog())
    filled = edit.autofill(p, footage_tl)
    after = build_timeline(p, np.array([]), 8.0, REG, footage=False, catalog=ProbeCatalog())
    assert filled > 0
    assert all(s.spec_index is not None for s in after.shots)
    assert all(sl.clip is not None for s in after.shots for sl in s.slots)
    assert [sl.clip.name for sl in after.shots[k].slots][1:] == ["tall.mp4", "a.mp4"]  # kept the manual picks


def test_autofill_one_section_leaves_the_others_alone(media):
    p = _project(media)
    footage_tl = build_timeline(p, np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog())
    chorus = next(i for i, s in enumerate(footage_tl.sections) if s.name == "Chorus")
    filled = edit.autofill(p, footage_tl, chorus)
    after = build_timeline(p, np.array([]), 8.0, REG, footage=False, catalog=ProbeCatalog())
    in_chorus = [s for s in after.shots if s.section == chorus]
    others = [s for s in after.shots if s.section != chorus]
    assert filled == sum(len(s.slots) for s in in_chorus) > 0
    assert all(s.spec_index is not None and all(sl.clip for sl in s.slots) for s in in_chorus)
    assert others and all(s.spec_index is None and not any(sl.clip for sl in s.slots) for s in others)
    assert not p.sections[0].shots  # the Verse wasn't pinned
    # Filling the whole project afterwards fills the rest.
    footage_tl = build_timeline(p, np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog())
    assert edit.autofill(p, footage_tl) == sum(len(s.slots) for s in others)


def test_autofill_rejects_a_missing_section(media):
    p = _project(media)
    footage_tl = build_timeline(p, np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog())
    with pytest.raises(ValueError):
        edit.autofill(p, footage_tl, len(footage_tl.sections))

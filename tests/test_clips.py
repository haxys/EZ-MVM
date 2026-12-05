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

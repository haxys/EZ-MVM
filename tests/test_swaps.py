"""Alternating side swaps: the middle of a triptych keeps playing while the outer thirds take turns changing."""

import subprocess

import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm.storage import project_from_dict, project_to_dict
from ezmvm.config import Clip, Project, SectionSpec, ShotSpec
from ezmvm.media import ffmpeg_exe, probe
from ezmvm.plugins import TransitionContext, default_registry
from ezmvm.timeline import build_timeline

REG = default_registry()
W, H, FPS = 192, 108, 25
PANELS = tuple(REG.create("layouts", "triptych").panels(W, H))


def _frame(name, t, changed, d=1.0):
    """Frame t seconds into `name` from solid red (old) to solid green (new); 'a'/'b' marks who shows."""
    ctx = TransitionContext(W, H, FPS, "triptych", "triptych", PANELS, PANELS, changed)
    graph = (f"color=c=red:s={W}x{H}:r={FPS}:d=2[a];color=c=0x00ff00:s={W}x{H}:r={FPS}:d=2[b];"
             + REG.create("transitions", name).filter("a", "b", "out", 0.0, d, ctx=ctx)
             + ";[out]format=rgb24[v]")
    raw = subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-filter_complex", graph,
                          "-map", "[v]", "-ss", f"{t:.3f}", "-frames:v", "1", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    img = np.frombuffer(raw, np.uint8).reshape(H, W, 3).astype(int)
    return np.where(img[..., 1] > img[..., 0] + 60, "b", np.where(img[..., 0] > img[..., 1] + 60, "a", "?"))


def test_panel_drop_changes_only_the_changed_panel():
    left = (PANELS[0],)
    start, mid = _frame("panel_drop", 0.0, left), _frame("panel_drop", 0.5, left)
    assert (start[:, :62] == "a").all()
    # Unchanged panels show the new shot, which carries the same (followed) footage.
    assert (mid[:, 66:] == "b").all()
    assert (mid[:40, :62] == "b").all() and (mid[-40:, :62] == "a").all()  # dropping in from the top


def test_panel_push_and_slide_directions():
    right = (PANELS[2],)
    push = _frame("panel_push", 0.5, right)
    assert (push[:40, 130:] == "b").all() and (push[-40:, 130:] == "a").all()
    slide_r = _frame("panel_slide", 0.5, right)  # right third: comes in from the right edge
    assert (slide_r[:, -20:] == "b").all() and (slide_r[:, 130:150] == "a").all()
    slide_l = _frame("panel_slide", 0.5, (PANELS[0],))  # left third: from the left edge
    assert (slide_l[:, :20] == "b").all() and (slide_l[:, 44:62] == "a").all()


@pytest.mark.parametrize("name", ["panel_pulse", "panel_flash", "panel_fade", "panel_shove"])
def test_other_panel_transitions_end_on_the_new_clip(name):
    first, last = _frame(name, 0.0, (PANELS[0],)), _frame(name, 0.94, (PANELS[0],))
    assert (first[:, :62] == "a").all() and (last[:, :62] == "b").mean() > 0.9
    assert (first[:, 66:] == "b").all()


def test_whole_frame_when_everything_changes():
    mid = _frame("panel_drop", 0.5, None)
    assert (mid[:40] == "b").all() and (mid[-40:] == "a").all()


def _pattern_project(media, layout="triptych", pattern="alternate", **section):
    p = Project(base_dir=media, clips=[Clip("tall.mp4"), Clip("a.mp4"), Clip("bounce.mp4"), Clip("b.mp4")])
    p.audio.path = "song.wav"
    p.beats.min_shot = 0.25
    p.clip_sync.enabled = False
    p.sections = [SectionSpec("Hook", 0.0, bpm=120, first_beat=0.0, every=1, layout=layout,
                              pattern=pattern, **section)]
    return p


def test_alternate_pattern_swaps_left_then_right(media):
    tl = build_timeline(_pattern_project(media), np.arange(0, 8, 0.5), 8.0, REG, footage=False, catalog=ProbeCatalog())
    shots = tl.shots
    assert len(shots) >= 8
    assert [s.follows for s in shots[0].slots] == [None, None, None]  # the first shot starts fresh
    for k, shot in enumerate(shots[1:], 1):
        swapped = 0 if k % 2 == 1 else 2
        assert [s.follows for s in shot.slots] == [None if j == swapped else j for j in range(3)], k
        assert shot.slots[1].color == shots[0].slots[1].color  # the centre never changes
    assert {s.transition for s in shots[:-1]} == {"panel_drop"}


def test_alternate_reverse_pattern_swaps_right_then_left(media):
    p = _pattern_project(media, pattern="alternate_reverse")
    tl = build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, footage=False, catalog=ProbeCatalog())
    for k, shot in enumerate(tl.shots[1:], 1):
        swapped = 2 if k % 2 == 1 else 0
        assert [s.follows for s in shot.slots] == [None if j == swapped else j for j in range(3)], k


def test_alternate_pattern_with_footage_keeps_the_centre_playing(media):
    tl = build_timeline(_pattern_project(media), np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())
    centre = [s.slots[1] for s in tl.shots]
    assert len({c.clip for c in centre}) == 1
    for prev, cur, shot in zip(centre, centre[1:], tl.shots):
        assert abs(cur.start - (prev.start + (shot.end - shot.start))) < 1e-6  # continuous


def test_pattern_respects_section_transitions_and_explicit_shots(media):
    p = _pattern_project(media, layout="split", transitions=["panel_slide", "panel_pulse"],
                         shots=[ShotSpec(beats=2, layout="single")])
    tl = build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, footage=False, catalog=ProbeCatalog())
    assert tl.shots[0].layout == "single"
    assert all(s.follows is None for s in tl.shots[1].slots)  # after a layout change: fresh
    assert [s.follows for s in tl.shots[2].slots] == [None, 1]
    assert [s.follows for s in tl.shots[3].slots] == [0, None]
    assert {s.transition for s in tl.shots[1:-1]} <= {"panel_slide", "panel_pulse"}


def test_unknown_pattern_fails(media):
    p = _pattern_project(media)
    p.sections[0].pattern = "zigzag"
    with pytest.raises(ValueError, match="zigzag"):
        build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, footage=False, catalog=ProbeCatalog())
    q = project_from_dict(project_to_dict(_pattern_project(media)), base_dir=media)
    assert q.sections[0].pattern == "alternate"


def test_alternate_pattern_renders(media, tmp_path):
    from ezmvm.render import render

    p = _pattern_project(media, transitions=["panel_drop", "panel_push", "panel_slide", "panel_pulse"])
    p.audio.end = 4.0
    p.output.path = str(tmp_path / "swaps.mp4")
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.output.preset = "ultrafast"
    assert abs(probe(render(p)).duration - 4.0) < 0.1

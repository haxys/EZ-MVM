"""Two-up (split) layouts: their transitions, squeezing a third clip in, and slots that follow across a cut."""

import subprocess

import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm.storage import project_from_dict, project_to_dict
from ezmvm.config import Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.media import ffmpeg_exe, probe
from ezmvm.plugins import TransitionContext, default_registry
from ezmvm.render import clip_sounds
from ezmvm.timeline import auto_layout_transition, build_timeline, describe

REG = default_registry()
W, H, FPS = 192, 108, 25


def _ctx(old, new):
    panels = lambda name: tuple(REG.create("layouts", name).panels(W, H))
    return TransitionContext(W, H, FPS, old, new, panels(old), panels(new))


def _frame(name, old, new, t, d=1.0):
    """Frame at t seconds into the transition `name`, from solid red (old shot) to solid green (new)."""
    graph = (f"color=c=red:s={W}x{H}:r={FPS}:d=2[a];color=c=0x00ff00:s={W}x{H}:r={FPS}:d=2[b];"
             + REG.create("transitions", name).filter("a", "b", "out", 0.0, d, ctx=_ctx(old, new))
             + ";[out]format=rgb24[v]")
    raw = subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-filter_complex", graph,
                          "-map", "[v]", "-ss", f"{t:.3f}", "-frames:v", "1", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    img = np.frombuffer(raw, np.uint8).reshape(H, W, 3)
    return np.where(img[..., 1] > 128, "b", np.where(img[..., 0] > 128, "a", "?"))  # who shows where


def test_split_mirror_and_auto_transitions():
    panels = REG.create("layouts", "split_mirror").panels(1920, 1080)
    assert [(p.x, p.w, p.slot, p.hflip) for p in panels] == [(0, 960, 0, False), (960, 960, 0, True)]
    pick = lambda a, b: auto_layout_transition(a, b, REG)
    assert pick("split", "triptych") == "squeeze_in"
    assert pick("triptych_mirror", "split") == "squeeze_out"
    assert pick("split", "single") == "split_open"
    assert pick("single", "split_mirror") == "split_close"
    assert pick("split", "split_mirror") == "split_slide"
    assert pick("triptych", "single") == "center_expand"  # unchanged


def test_split_point_and_columns():
    ctx = _ctx("split", "triptych")
    assert ctx.split_point() == W // 2 and ctx.columns() == (64, 64)
    assert _ctx("single", "single").split_point() == W // 2
    assert ctx.column_spans(ctx.from_panels) == [(0, 96), (96, 96)]
    assert _ctx("single", "single").column_spans(()) is None


def test_squeeze_in_opens_the_centre_and_squeezes_the_sides():
    S, C = 64, 64
    start, mid, end = (_frame("squeeze_in", "split", "triptych", t) for t in (0.0, 0.5, 0.96))
    assert (start == "a").all()                                   # just the two halves
    row = mid[H // 2]
    assert row[W // 2] == "b" and row[3] == "a" and row[-3] == "a"  # centre opening at the seam
    assert row[S + 4] == "a" and row[S + C - 4] == "a"            # ... not yet full width
    assert (end[:, S + 2:S + C - 2] == "b").all() and (end[:, :S - 2] == "a").all() and (end[:, S + C + 2:] == "a").all()


def test_squeeze_out_closes_the_centre():
    S, C = 64, 64
    start, end = _frame("squeeze_out", "triptych", "split", 0.0), _frame("squeeze_out", "triptych", "split", 0.98)
    # Old centre column, new halves at the sides; then only the new halves.
    assert (start[:, S + 2:S + C - 2] == "a").all() and (start[:, :S - 2] == "b").all()
    assert (end == "b").mean() > 0.97


@pytest.mark.parametrize("name", ["split_open", "split_close", "split_slide", "split_slide_reverse"])
def test_split_transitions_go_from_old_to_new(name):
    first, mid, last = (_frame(name, "split", "split", t) for t in (0.0, 0.5, 0.98))
    assert (first == "a").mean() > 0.97 and (last == "b").mean() > 0.97
    assert 0.2 < (mid == "b").mean() < 0.8


def test_cascade_uses_two_columns_for_a_split():
    f = _frame("column_cascade", "single", "split", 0.55)
    # Two columns, the left one ahead of the right one (thirds would split the frame at W/3).
    assert (f[H // 2, :W // 2] == "b").all() and f[H // 2, -2] == "a"


def test_split_slide_reverse_mirrors_split_slide():
    # Halfway, the new left half has come in from below (split_slide) or above (the reverse), and the
    # right half the other way.
    fwd, rev = _frame("split_slide", "split", "split", 0.3), _frame("split_slide_reverse", "split", "split", 0.3)
    left, right = W // 4, 3 * W // 4
    assert fwd[-3, left] == "b" and fwd[2, left] == "a" and fwd[2, right] == "b" and fwd[-3, right] == "a"
    assert rev[2, left] == "b" and rev[-3, left] == "a" and rev[-3, right] == "b" and rev[2, right] == "a"


def test_cascade_reverse_runs_right_to_left():
    f = _frame("column_cascade_reverse", "single", "split", 0.55)
    assert (f[H // 2, W // 2:] == "b").all() and f[H // 2, 1] == "a"


def test_mirrors_are_never_auto_picked():
    pick = lambda a, b: auto_layout_transition(a, b, REG)
    for a, b in (("split", "split_mirror"), ("single", "split"), ("triptych", "split"), ("wide_left", "wide_right")):
        assert pick(a, b) not in ("split_slide_reverse", "column_cascade_reverse")


def _follow_project(media, tail=None):
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.beats.min_shot = 0.25
    p.transitions.duration = 0.2
    p.clip_sync.enabled = False
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=4, layout="split", transition="squeeze_in",
                 slots=[SlotSpec(clip="a.mp4", start=0.5, audio=True), SlotSpec(clip="talk.mp4", audio=True)]),
        ShotSpec(beats=4, layout="triptych", transition=tail,
                 slots=[SlotSpec(follow="left"), SlotSpec(clip="tall.mp4"), SlotSpec(follow="right")]),
        ShotSpec(beats=4, layout="split", slots=[SlotSpec(follow="left"), SlotSpec(follow="right", volume=0.5)]),
    ])]
    return p


def test_followed_slots_carry_on_where_they_left_off(media):
    p = _follow_project(media)
    q = project_from_dict(project_to_dict(p), base_dir=media)
    assert q.sections[0].shots[1].slots[0].follow == "left"
    tl = build_timeline(q, np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())
    s0, s1, s2 = tl.shots[:3]
    assert s0.transition == "squeeze_in" and s1.layout == "triptych"
    left, centre, right = s1.slots
    assert left.clip.name == "a.mp4" and abs(left.start - (0.5 + 2.0)) < 1e-6  # 2 s into the clip later
    assert right.clip.name == "talk.mp4" and abs(right.start - 2.0) < 1e-6
    assert centre.clip.name == "tall.mp4" and centre.follows is None
    assert left.audio and right.audio  # sound settings carry over unless set
    # A chain of follows keeps going: shot 3 continues shot 2's sides.
    assert s2.slots[0].clip.name == "a.mp4" and abs(s2.slots[0].start - 4.5) < 1e-6
    assert s2.slots[1].clip.name == "talk.mp4" and abs(s2.slots[1].start - 4.0) < 1e-6
    assert "...talk.mp4" in describe(tl)


def test_followed_sound_plays_on_instead_of_crossfading_with_itself(media):
    tl = build_timeline(_follow_project(media), np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())
    sounds = clip_sounds(tl)  # a.mp4 has no sound; talk.mp4 plays through shots 1-2, then at 50% in shot 3
    assert len(sounds) == 2
    first, second = sounds
    assert first.at == 0.0 and abs(first.length - (tl.shots[1].end + tl.shots[1].transition_duration)) < 1e-6 and first.start == 0.0
    assert second.at == tl.shots[2].start and second.volume == 0.5


def test_animatic_follow_keeps_the_placeholder(media):
    tl = build_timeline(_follow_project(media), np.arange(0, 8, 0.5), 8.0, REG, footage=False, catalog=ProbeCatalog())
    a, b = tl.shots[0].slots[1], tl.shots[1].slots[2]
    assert b.clip.name == "talk.mp4" and b.color == a.color


def test_follow_errors_name_the_problem(media):
    p = _follow_project(media)
    p.sections[0].shots[1].slots[0].follow = "center"
    with pytest.raises(ValueError, match="slots left, right"):
        build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())
    p.sections[0].shots[0].slots[0].follow = "left"
    with pytest.raises(ValueError, match="first shot"):
        build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())


def test_split_layouts_render(media, tmp_path):
    from ezmvm.render import render

    p = _follow_project(media, tail="squeeze_out")
    p.audio.end = 6.0
    p.output.path = str(tmp_path / "split.mp4")
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.output.preset = "ultrafast"
    p.sections[0].shots.append(ShotSpec(beats=2, layout="split_mirror", slots=[SlotSpec(clip="b.mp4")]))
    p.sections[0].shots[2].transition = "split_slide"
    p.sections[0].shots[2].beats = 2
    info = probe(render(p))
    assert info.has_audio and abs(info.duration - 6.0) < 0.1


# ----------------------------------------------------------------------------- 2/3 + 1/3
def test_wide_layouts_line_up_with_the_triptych():
    tri = [(p.x, p.w) for p in REG.create("layouts", "triptych").panels(1920, 1080)]
    left = REG.create("layouts", "wide_left").panels(1920, 1080)
    right = REG.create("layouts", "wide_right").panels(1920, 1080)
    assert [(p.x, p.w, p.slot) for p in left] == [(0, 1280, 0), (1280, 640, 1)]
    assert [(p.x, p.w, p.slot) for p in right] == [(0, 640, 0), (640, 1280, 1)]
    assert left[1].x == tri[2][0] and right[1].x == tri[1][0]  # seams sit on triptych column edges
    assert REG.get("layouts", "wide_left").slots == ["wide", "narrow"]
    assert REG.get("layouts", "wide_right").slots == ["narrow", "wide"]


def test_overlapping_panels_count_what_is_visible():
    from ezmvm.plugins import Panel
    from ezmvm.plugins.base import visible_columns

    inset = [Panel(0, 0, 1920, 1080, 1), Panel(0, 0, 640, 1080, 0)]  # a background with a third drawn on top
    assert visible_columns(inset, 1920) == [(0, 640), (640, 1280)]


def test_inset_is_drawn_over_the_background(media, tmp_path):
    from ezmvm.plugins import Layout, Panel
    from ezmvm.render import render_animatic

    class Inset(Layout):  # later panels draw on top, whatever their slot order
        name = "test_inset"
        slots = ["narrow", "wide"]

        def panels(self, width, height):
            return [Panel(0, 0, width, height, 1), Panel(0, 0, (width // 3) // 2 * 2, height, 0)]

    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.audio.end = 2.0
    p.animatic.path = str(tmp_path / "inset.mp4")
    p.animatic.width, p.animatic.height = 192, 108
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[ShotSpec(
        beats=4, layout="test_inset", slots=[SlotSpec(color="#00ff00"), SlotSpec(color="#ff0000")])])]
    reg = default_registry()
    reg.register(Inset)
    out = render_animatic(p, registry=reg)
    raw = subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-ss", "1.0", "-i", str(out),
                          "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    img = np.frombuffer(raw, np.uint8).reshape(108, 192, 3)
    g, r = img[20:90, 10:54].reshape(-1, 3).mean(0), img[20:90, 120:180].reshape(-1, 3).mean(0)
    assert g[1] > g[0] + 60   # narrow (green) on top in the left third
    assert r[0] > r[1] + 60   # wide (red) behind, visible on the right


def test_wide_layout_auto_transitions():
    pick = lambda a, b: auto_layout_transition(a, b, REG)
    assert pick("split", "wide_left") == "seam_shift" and pick("wide_left", "wide_right") == "seam_shift"
    assert pick("wide_right", "split_mirror") == "seam_shift"
    assert pick("wide_left", "wide_left") == "split_slide" and pick("split", "split_mirror") == "split_slide"
    assert pick("single", "wide_right") == "split_close" and pick("wide_left", "single") == "split_open"
    assert pick("wide_left", "triptych") == "squeeze_in" and pick("triptych", "wide_right") == "squeeze_out"


def test_seam_shift_moves_the_seam():
    # Halves -> 2/3 + 1/3 (seam 96 -> 128): the growing left panel is the new shot, the shrinking right the old.
    start, mid, end = (_frame("seam_shift", "split", "wide_left", t) for t in (0.0, 0.5, 0.94))
    assert (start[:, :94] == "b").all() and (start[:, 98:] == "a").all()
    assert (mid[:, :108] == "b").all() and (mid[:, 116:] == "a").all()  # seam halfway, at ~112
    assert (end[:, :124] == "b").all() and (end[:, 131:] == "a").all()
    # 2/3 left -> 2/3 right (seam 128 -> 64): now the right panel grows, so it's the new shot.
    mid = _frame("seam_shift", "wide_left", "wide_right", 0.5)
    assert (mid[:, :92] == "a").all() and (mid[:, 100:] == "b").all()


def test_squeeze_into_a_triptych_from_two_thirds():
    # wide_left -> triptych: the centre opens at the 2/3 seam and grows left; the narrow panel stays put.
    mid, end = (_frame("squeeze_in", "wide_left", "triptych", t) for t in (0.5, 0.94))
    row = mid[H // 2]
    assert row[110] == "b" and row[90] == "a" and (row[130:] == "a").all()
    assert (end[:, 66:126] == "b").all() and (end[:, :62] == "a").all() and (end[:, 130:] == "a").all()


def test_wide_layouts_get_matching_footage(media, tmp_path):
    from ezmvm.config import Clip

    p = Project(base_dir=media, clips=[Clip("a.mp4"), Clip("tall.mp4")])
    p.audio.path = "song.wav"
    p.beats.min_shot = 0.25
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=4, layout="wide_left"), ShotSpec(beats=4, layout="wide_right")])]
    tl = build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())
    left, right = tl.shots[0], tl.shots[1]
    assert [s.clip.name for s in left.slots] == ["a.mp4", "tall.mp4"]   # wide panel, narrow panel
    assert [s.clip.name for s in right.slots] == ["tall.mp4", "a.mp4"]
    assert left.transition == "seam_shift"

    p.audio.end = 4.0
    p.output.path = str(tmp_path / "wide.mp4")
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.output.preset = "ultrafast"
    p.sections[0].shots = [ShotSpec(beats=2, layout=lay) for lay in
                           ("single", "wide_left", "wide_right", "triptych", "wide_left", "split", "single")]
    from ezmvm.render import render
    info = probe(render(p))
    assert abs(info.duration - 4.0) < 0.1


def test_a_plugin_transition_can_claim_a_layout_change():
    """Open for extension: a new transition says which changes it suits; auto-fill picks it without code changes."""
    from ezmvm.plugins import LayoutChange, Registry, Transition
    from ezmvm.builtin import layouts, layout_transitions

    class Grand(Transition):
        name = "grand_entrance"
        auto_priority = 50

        @classmethod
        def suits(cls, change: LayoutChange) -> bool:
            return (change.panels_before, change.panels_after) == (1, 3)

        def filter(self, left, right, out, offset, duration, **kw):
            return f"[{left}][{right}]overlay[{out}]"

    reg = Registry()
    layouts.register(reg)
    layout_transitions.register(reg)
    assert auto_layout_transition("single", "triptych", reg) == "columns_in"
    reg.register(Grand)
    assert auto_layout_transition("single", "triptych", reg) == "grand_entrance"
    assert auto_layout_transition("triptych", "single", reg) == "center_expand"  # others keep theirs
    assert auto_layout_transition("single", "triptych", reg, follows=True) == "panel_drop"

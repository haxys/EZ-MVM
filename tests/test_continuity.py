"""Transitions never animate a panel whose clip continues across the cut: only the changing parts move."""

import subprocess

import numpy as np
import pytest

from ezmvm.framing import continuity
from ezmvm.media import ffmpeg_exe
from ezmvm.plugins import TransitionContext, default_registry
from ezmvm.render.filters import pin_kept

REG = default_registry()
W, H, FPS = 192, 108, 25
TRI = tuple(REG.create("layouts", "triptych").panels(W, H))
SINGLE = tuple(REG.create("layouts", "single").panels(W, H))


def _grid(graph: str, t: float) -> np.ndarray:
    raw = subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-filter_complex",
                          graph + ";[out]format=rgb24[v]", "-map", "[v]", "-ss", f"{t:.3f}", "-frames:v", "1",
                          "-f", "rawvideo", "-"], check=True, capture_output=True).stdout
    img = np.frombuffer(raw, np.uint8).reshape(H, W, 3).astype(int)
    return np.where(img[..., 1] > img[..., 0] + 60, "b", np.where(img[..., 0] > img[..., 1] + 60, "a", "?"))


SOURCES = f"color=c=red:s={W}x{H}:r={FPS}:d=2[a];color=c=0x00ff00:s={W}x{H}:r={FPS}:d=2[b];"


def test_continuity_splits_the_frame_into_changed_and_kept():
    changed, kept = continuity(W, H, TRI, TRI, [None] * 3, [None] * 3, [None, 1, None], True)
    assert [p.slot for p in changed] == [0, 2]
    assert [(p.slot, p.x, p.w) for p in kept] == [(1, TRI[1].x, TRI[1].w)]
    assert continuity(W, H, SINGLE, TRI, [None], [None] * 3, [None] * 3, False) == (None, ())


@pytest.mark.parametrize("name", ["slideleft", "fadeblack", "circleopen", "wipedown"])
def test_xfade_transitions_only_animate_the_changing_panels(name):
    changed, kept = continuity(W, H, TRI, TRI, [None] * 3, [None] * 3, [0, None, 2], True)
    ctx = TransitionContext(W, H, FPS, "triptych", "triptych", TRI, TRI, changed, kept)
    graph = SOURCES + REG.create("transitions", name).filter("a", "b", "out", 0.0, 1.0, ctx=ctx)
    c0, c1 = TRI[1].x, TRI[1].x + TRI[1].w
    for t in (0.0, 0.3, 0.5, 0.7):
        g = _grid(graph, t)
        # The continuing side panels show the new shot (the same clip, carrying on) the whole time.
        assert (g[:, :TRI[0].w - 2] == "b").all() and (g[:, c1 + 2:] == "b").all(), t
    assert (_grid(graph, 0.0)[:, c0 + 2:c1 - 2] == "a").mean() > 0.95
    assert (_grid(graph, 0.97)[:, c0 + 2:c1 - 2] == "b").mean() > 0.9


def test_xfade_without_continuity_is_unchanged():
    t = REG.create("transitions", "fade")
    plain = t.filter("a", "b", "out", 1.0, 0.5)
    assert plain == "[a][b]xfade=transition=fade:duration=0.500:offset=1.000[out]"
    ctx = TransitionContext(W, H, FPS, "single", "triptych", SINGLE, TRI)
    assert t.filter("a", "b", "out", 1.0, 0.5, ctx=ctx) == plain


@pytest.mark.parametrize("name", ["columns_out", "column_cascade", "center_collapse"])
def test_pinned_layout_transitions_leave_the_continued_panel_alone(name):
    # Single -> triptych where the centre third carries on the old clip.
    changed = (TRI[0], TRI[2])
    kept = (TRI[1],)
    trans = REG.create("transitions", name)
    assert not trans.keeps_continuity
    ctx = TransitionContext(W, H, FPS, "single", "triptych", SINGLE, TRI, changed, kept)
    graph = SOURCES + pin_kept(trans, "a", "b", "out", 0.5, 1.0, ctx)
    c0, c1 = TRI[1].x, TRI[1].x + TRI[1].w
    for t in (0.6, 0.9, 1.2, 1.45):
        assert (_grid(graph, t)[:, c0:c1] == "b").all(), t
    before, during = _grid(graph, 0.2), _grid(graph, 0.9)
    assert (before == "a").all()                                   # untouched before the transition
    assert (during[:, :c0] != "b").any() or (during[:, c1:] != "b").any()  # the sides still animate
    assert (_grid(graph, 1.8) == "b").all()


def test_pin_kept_is_the_plain_transition_when_nothing_continues():
    trans = REG.create("transitions", "columns_out")
    ctx = TransitionContext(W, H, FPS, "triptych", "single", TRI, SINGLE)
    assert pin_kept(trans, "a", "b", "out", 0.5, 1.0, ctx) == trans.filter("a", "b", "out", 0.5, 1.0, ctx=ctx)


def test_transitions_that_handle_continuity_say_so():
    for name in ("panel_drop", "panel_fade", "squeeze_in", "squeeze_out", "seam_shift", "fade", "slideleft"):
        assert REG.create("transitions", name).keeps_continuity, name
    for name in ("columns_in", "columns_out", "center_expand", "split_open", "split_slide"):
        assert not REG.create("transitions", name).keeps_continuity, name


def _centre_frames(media, tmp_path, transition, name):
    from ezmvm.config import Clip, Project, SectionSpec, ShotSpec, SlotSpec
    from ezmvm.render import render

    p = Project(base_dir=media, clips=[Clip("a.mp4"), Clip("tall.mp4"), Clip("b.mp4")])
    p.audio.path = "song.wav"
    p.audio.end = 3.0
    p.output.path = str(tmp_path / f"{name}.mp4")
    p.output.width, p.output.height, p.output.fps = 192, 108, 25
    p.output.preset = "ultrafast"
    p.clip_sync.enabled = False
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=2, layout="single", slots=[SlotSpec(clip="a.mp4")], transition=transition,
                 transition_duration=0.8),
        ShotSpec(beats=4, layout="triptych", slots=[SlotSpec(clip="tall.mp4"), SlotSpec(follow="main"),
                                                    SlotSpec(clip="b.mp4")])])]
    out = render(p)
    raw = subprocess.run([ffmpeg_exe(), "-v", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 108, 192, 3).astype(int)
    return frames[:, :, TRI[1].x + 4:TRI[1].x + TRI[1].w - 4]


@pytest.mark.parametrize("transition", ["columns_out", "fadeblack"])
def test_a_rendered_transition_keeps_the_continued_centre_playing(media, tmp_path, transition):
    """Single -> triptych with the centre carrying on: the centre plays the same as with a hard cut."""
    cut = _centre_frames(media, tmp_path, "cut", "cut")
    moved = _centre_frames(media, tmp_path, transition, transition)
    assert len(cut) == len(moved)
    window = slice(26, 44)  # the cut is at 1.0 s; the transition runs 1.0-1.8 s
    assert np.abs(cut[window] - moved[window]).mean() < 4  # only encoding noise

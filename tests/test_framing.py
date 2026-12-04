"""A clip that continues across a cut keeps its place on screen; the new panel shows a window of it."""

import subprocess

import numpy as np

from ezmvm.media import ProbeCatalog
from ezmvm.config import Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.framing import Placement, carry, changed_regions, cover, plan_placements
from ezmvm.media import ffmpeg_exe
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline
from conftest import make

REG = default_registry()
W, H = 1920, 1080


def panels(name, w=W, h=H):
    return REG.create("layouts", name).panels(w, h)


def test_fresh_clips_are_centred_and_continued_ones_stay_put():
    full, (wide, narrow) = panels("single")[0], panels("wide_left")
    assert cover(full, 1280, 720) == Placement(0, 0, 1920, 1080)
    assert cover(wide, 1280, 720) == Placement(-320, 0, 1920, 1080)  # a new clip is centred in its 2/3
    # Full frame -> wide left: same pixels, so the clip's left edge stays on the frame's left edge.
    assert carry(Placement(0, 0, 1920, 1080), wide, 1280, 720) == Placement(0, 0, 1920, 1080)
    # Centred in wide_left -> wide_right: it has to move; it slides just enough to line up on the right.
    right_wide = panels("wide_right")[1]
    assert carry(Placement(-320, 0, 1920, 1080), right_wide, 1280, 720) == Placement(0, 0, 1920, 1080)
    # A vertical clip in a 1/3 column that goes full frame is too small: scaled up around its centre.
    tall = cover(narrow, 1080, 1920)
    assert tall == Placement(1280, -29, 640, 1138)
    big = carry(tall, full, 1080, 1920)
    assert big.w >= 1920 and big.h >= 1080 and big.x == 0 and big.y <= 0 and big.y + big.h >= 1080


def _shots(*specs):
    """Minimal shots: (layout, [(clip or None, follows)])."""
    class S:
        def __init__(self, layout, slots):
            self.layout = layout
            self.slots = [type("Slot", (), {"clip": c, "follows": f})() for c, f in slots]
    return [S(lay, sl) for lay, sl in specs]


def test_kristens_drop_in_chain_keeps_the_background_still():
    """Full frame, then verticals drop in on the right, centre and left while the clip keeps playing."""
    shots = _shots(("single", [("bg", None)]),
                   ("wide_left", [("bg", 0), ("v1", None)]),
                   ("triptych", [("bg", 0), ("v2", None), ("v1", 1)]),
                   ("triptych", [("v3", None), ("v2", 1), ("v1", 2)]))
    sizes = {"bg": (1280, 720), "v1": (1080, 1920), "v2": (1080, 1920), "v3": (1080, 1920)}
    pl = plan_placements(shots, panels, sizes.get)
    assert pl[0][0] == pl[1][0] == pl[2][0] == Placement(0, 0, 1920, 1080)
    assert pl[1][1] == pl[2][2] == pl[3][2]  # the first vertical stays in the right column

    def changed(k):
        follows = [s.follows for s in shots[k + 1].slots]
        reg = changed_regions(W, H, panels(shots[k].layout), panels(shots[k + 1].layout), pl[k], pl[k + 1],
                              follows, shots[k].layout == shots[k + 1].layout)
        return [(p.x, p.w) for p in reg]

    assert changed(0) == [(1280, 640)]   # only the right third changes
    assert changed(1) == [(640, 640)]    # then only the centre
    assert changed(2) == [(0, 640)]      # then only the left


def test_wide_left_to_wide_right_reveals_the_continued_clip():
    shots = _shots(("single", [("bg", None)]),
                   ("wide_left", [("bg", 0), ("v1", None)]),
                   ("wide_right", [("v2", None), ("bg", 0)]))
    pl = plan_placements(shots, panels, {"bg": (1280, 720), "v1": (1080, 1920), "v2": (1080, 1920)}.get)
    assert pl[2][1] == Placement(0, 0, 1920, 1080)  # right-aligned: same picture, nothing moves
    reg = changed_regions(W, H, panels("wide_left"), panels("wide_right"), pl[1], pl[2], [None, 0], False)
    # The new vertical drops in on the left; the old one's third reveals the clip under it.
    assert sorted((p.x, p.w) for p in reg) == [(0, 640), (1280, 640)]


def test_nothing_continues_means_everything_changes():
    tri = panels("triptych")
    assert changed_regions(W, H, panels("single"), tri, [None], [None] * 3, [None] * 3, False) is None
    # Same layout, fitted per panel (no sizes known): following the same slot still keeps it.
    reg = changed_regions(W, H, tri, tri, [None] * 3, [None] * 3, [None, 1, None], True)
    assert [p.slot for p in reg] == [0, 2]


def test_continuing_across_a_layout_change_picks_panel_drop(media):
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.clip_sync.enabled = False
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=2, layout="single", slots=[SlotSpec(clip="a.mp4")]),
        ShotSpec(beats=2, layout="wide_left", slots=[SlotSpec(follow="main"), SlotSpec(clip="tall.mp4")]),
        ShotSpec(beats=2, layout="single", slots=[SlotSpec(clip="b.mp4")]),
    ])]
    tl = build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())
    assert tl.shots[0].transition == "panel_drop"
    assert tl.shots[1].transition == "split_open"  # no continuation: the usual layout move


def _frame(path, t, w, h):
    raw = subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", str(path),
                          "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3).astype(int)


def test_rendered_clip_does_not_move_when_it_continues_into_a_narrower_panel(media, tmp_path):
    from ezmvm.render import render

    # A still picture whose red channel is its x position, so any horizontal shift shows.
    make(media / "ramp.mp4", "-f", "lavfi", "-i", "nullsrc=s=320x180:r=25:d=4,geq=r='X*255/W':g=128:b=64",
         "-pix_fmt", "yuv420p")
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.audio.end = 2.0
    p.clip_sync.enabled = False
    p.output.path = str(tmp_path / "out.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset = 192, 108, 25, "ultrafast"
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=2, layout="single", transition="cut", slots=[SlotSpec(clip="ramp.mp4")]),
        ShotSpec(beats=2, layout="wide_left", slots=[SlotSpec(follow="main"), SlotSpec(clip="tall.mp4")]),
    ])]
    out = render(p)
    before, after = _frame(out, 0.6, 192, 108), _frame(out, 1.4, 192, 108)
    wide = (192 // 3) // 2 * 2
    diff = np.abs(before[20:90, 4:192 - wide - 4, 0] - after[20:90, 4:192 - wide - 4, 0]).mean()
    assert diff < 6, diff  # same pixels (a centred re-crop would shift the ramp by 1/6 of the frame: ~40)


def test_drop_in_chain_renders_and_keeps_the_background_during_transitions(media, tmp_path):
    from ezmvm.render import render

    make(media / "ramp.mp4", "-f", "lavfi", "-i", "nullsrc=s=320x180:r=25:d=6,geq=r='X*255/W':g=128:b=64",
         "-pix_fmt", "yuv420p")
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.audio.end = 5.0
    p.clip_sync.enabled = False
    p.transitions.duration = 0.4
    p.output.path = str(tmp_path / "chain.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset = 192, 108, 25, "ultrafast"
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=2, layout="single", slots=[SlotSpec(clip="ramp.mp4")]),
        ShotSpec(beats=2, layout="wide_left", transition="squeeze_in",
                 slots=[SlotSpec(follow="main"), SlotSpec(clip="tall.mp4")]),
        ShotSpec(beats=2, layout="triptych", transition="squeeze_out",
                 slots=[SlotSpec(follow="wide"), SlotSpec(clip="b.mp4"), SlotSpec(follow="narrow")]),
        ShotSpec(beats=2, layout="wide_left", transition="seam_shift",
                 slots=[SlotSpec(follow="left"), SlotSpec(follow="right")]),
        ShotSpec(beats=2, layout="split", slots=[SlotSpec(follow="wide"), SlotSpec(follow="narrow")]),
    ])]
    out = render(p)
    side = (192 // 3) // 2 * 2
    first = _frame(out, 0.5, 192, 108)[20:90, 4:side - 4, 0]
    # During panel_drop, squeeze_in, squeeze_out and seam_shift, and between them, the left third never moves.
    for t in (1.2, 1.6, 2.2, 2.6, 3.2, 3.6, 4.2):
        diff = np.abs(_frame(out, t, 192, 108)[20:90, 4:side - 4, 0] - first).mean()
        assert diff < 6, (t, diff)

"""Per-slot alignment: which side of a clip wider than its panel stays in view."""

import pytest

from ezmvm.choreography import Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.framing import Placement, align_fraction, continuity, cover, plan_placements
from ezmvm.plugins import default_registry
from ezmvm.render import Renderer
from ezmvm.render.filters import fit_filter
from ezmvm.storage import load_project, save_project
from ezmvm.timeline import Slot, TimelineShot

REG = default_registry()
W, H = 1920, 1080


def panels(name):
    return REG.create("layouts", name).panels(W, H)


def _shots(*specs):
    """Minimal shots: (layout, [(clip, follows, align)])."""
    class S:
        def __init__(self, layout, slots):
            self.layout = layout
            self.slots = [type("Slot", (), {"clip": c, "follows": f, "align": a})() for c, f, a in slots]
    return [S(lay, sl) for lay, sl in specs]


def test_align_lines_the_clip_up_with_the_panel_edge():
    square = panels("triptych")[0]  # a 640-wide column; a 16:9 clip overflows it on both sides
    centre = cover(square, 1280, 720)
    left = cover(square, 1280, 720, align_fraction("left"))
    right = cover(square, 1280, 720, align_fraction("right"))
    assert centre == cover(square, 1280, 720, align_fraction(None)) == cover(square, 1280, 720, 0.5)
    assert left == Placement(square.x, 0, 1920, 1080)  # left edges meet, the right side is cut off
    assert right.x + right.w == square.x + square.w  # right edges meet, the left side is cut off
    assert left.crop(square) == (0, 0) and right.crop(square) == (1920 - square.w, 0)


def test_a_continued_clip_keeps_its_place_unless_its_slot_sets_align():
    shots = _shots(("single", [("bg", None, None)]),
                   ("triptych", [("bg", 0, None), ("v", None, None), ("w", None, None)]),
                   ("triptych", [("bg", 0, "center"), ("v", 1, None), ("w", 2, None)]))
    sizes = {"bg": (1280, 720), "v": (1080, 1920), "w": (1080, 1920)}
    pl = plan_placements(shots, panels, sizes.get)
    assert pl[1][0] == pl[0][0] == Placement(0, 0, 1920, 1080)  # kept: the frame's left third
    assert pl[2][0] == cover(panels("triptych")[0], 1280, 720)  # re-framed around the column's centre
    # The re-framed panel is no longer the same pixels, so a transition animates it; the others carry on.
    changed, kept = continuity(W, H, panels("triptych"), panels("triptych"), pl[1], pl[2], [0, 1, 2], True)
    assert [p.slot for p in changed] == [0] and sorted(p.slot for p in kept) == [1, 2]


def test_fit_filter_places_the_crop_or_padding():
    assert fit_filter(640, 1080, "crop") == fit_filter(640, 1080, "crop", 0.5)
    assert "crop=640:1080:(iw-ow)*0:(ih-oh)/2" in fit_filter(640, 1080, "crop", 0.0)
    assert "crop=640:1080:(iw-ow)*1:(ih-oh)/2" in fit_filter(640, 1080, "crop", 1.0)
    assert "pad=640:1080:(ow-iw)*1:" in fit_filter(640, 1080, "pad", 1.0)


def test_shot_job_crops_the_aligned_side(tmp_path):
    p = Project(base_dir=tmp_path)
    p.animatic.width, p.animatic.height, p.animatic.fps = 192, 108, 12
    r = Renderer(p, animatic=True)
    clip = tmp_path / "wide.mp4"
    shot = TimelineShot(0.0, 2.0, 0, "triptych",
                        [Slot(clip, 0.0, "a", "#000", align="right"), Slot(None, 0.0, "b", "#111"),
                         Slot(None, 0.0, "c", "#222")], None)
    pn = REG.create("layouts", "triptych").panels(192, 108)[0]
    place = cover(pn, 1280, 720, align_fraction("right"))
    script = r.shot_job(0, shot, placements=[place, None, None])
    graph = script.files[script.script]
    assert f"crop={pn.w}:{pn.h}:{place.w - pn.w}:0" in graph
    # Mirrored or shared panels have no placement: the fit filter does the aligning.
    unplaced = r.shot_job(1, shot)
    assert "(iw-ow)*1:(ih-oh)/2" in unplaced.files[unplaced.script]


def test_align_is_saved_and_validated(tmp_path):
    p = Project(base_dir=tmp_path)
    p.sections = [SectionSpec("Verse", 0.0, shots=[ShotSpec(beats=4, slots=[SlotSpec(clip="x.mp4", align="right")])])]
    save_project(p, tmp_path / "p.toml")
    assert 'align = "right"' in (tmp_path / "p.toml").read_text()
    assert load_project(tmp_path / "p.toml").sections[0].shots[0].slots[0].align == "right"
    p.sections[0].shots[0].slots[0].align = "middle"
    assert any("align" in x for x in p.validate(animatic=True))

"""Variety "Varied layouts": patterns fill gaps, held clips last, the library and project copies."""

import numpy as np
import pytest

from conftest import make
from ezmvm.media import ProbeCatalog
from ezmvm.storage import load_project, save_project
from ezmvm import edit
from ezmvm import patterns as pt
from ezmvm.config import Clip, Pattern, PatternStep, Project, SectionSpec, effective_variety
from ezmvm.plugins import default_registry
from ezmvm.timeline import PatternFill, build_timeline

REG = default_registry()
BEATS = np.arange(0.0, 32.0, 0.5)  # 120 BPM: a 4/4 bar is 2 s


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    path = tmp_path / "lib" / "patterns.toml"
    monkeypatch.setenv("EZMVM_PATTERNS", str(path))
    return path


@pytest.fixture(scope="module")
def footage(tmp_path_factory):
    d = tmp_path_factory.mktemp("footage")
    for n in range(4):
        make(d / f"wide{n}.mp4", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=3")
        make(d / f"tall{n}.mp4", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=25:d=5")
    make(d / "long.mp4", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=12")
    make(d / "longtall.mp4", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=25:d=12")
    return d


def project(base, **variety):
    p = Project(base_dir=base, clips=[Clip(f.name) for f in sorted(base.glob("*.mp4"))])
    p.transitions.pool = ["cut"]
    p.beats.min_shot = 0.25
    p.variety.layouts = True
    for k, v in variety.items():
        setattr(p.variety, k, v)
    return p


def test_builtin_patterns_are_valid():
    pats = pt.builtin_patterns()
    assert len(pats) >= 8
    for p in pats:
        assert pt.check(p, REG) == [], p.name


def test_layouts_vary_and_follow_carries_clips(footage):
    p = project(footage)
    tl = build_timeline(p, BEATS, 32.0, REG, catalog=ProbeCatalog())
    assert len({s.layout for s in tl.shots}) >= 3
    assert all(s.pattern for s in tl.shots)
    assert tl.shots[-1].end == 32.0
    a = build_timeline(project(footage), BEATS, 32.0, REG, catalog=ProbeCatalog())
    assert [(s.layout, s.start) for s in a.shots] == [(s.layout, s.start) for s in tl.shots]  # deterministic
    for k, s in enumerate(tl.shots):  # no shot outruns its clip: carried-over clips were cast long enough
        for sl in s.slots:
            if sl.follows is not None:
                assert sl.clip == tl.shots[k - 1].slots[sl.follows].clip


def test_held_role_gets_a_clip_that_lasts(footage):
    p = project(footage, patterns=["Long hold"])
    p.patterns = [Pattern("Long hold", [PatternStep("single", 2, ["A"]), PatternStep("split", 1, ["A", "B"])])]
    tl = build_timeline(p, BEATS, 6.0, REG, catalog=ProbeCatalog())
    assert [s.layout for s in tl.shots] == ["single", "split"]
    held = tl.shots[0].slots[0].clip
    assert held.name == "long.mp4"  # the only widescreen clip that lasts 6 s
    assert tl.shots[1].slots[0].clip == held


def test_pattern_the_footage_cant_play_is_skipped(footage, tmp_path):
    for n in range(3):
        make(tmp_path / f"s{n}.mp4", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=3")
    p = project(tmp_path, patterns=["Long hold", "Full frame"])
    p.patterns = [Pattern("Long hold", [PatternStep("single", 2, ["A"]), PatternStep("split", 2, ["A", "B"])])]
    tl = build_timeline(p, BEATS, 16.0, REG, catalog=ProbeCatalog())
    assert {s.pattern for s in tl.shots} == {"Full frame"}


def test_pool_limits_patterns_and_sections_override(footage):
    p = project(footage, patterns=["Triptych"])
    assert {s.layout for s in build_timeline(p, BEATS, 16.0, REG, catalog=ProbeCatalog()).shots} == {"triptych"}
    p.variety.layouts = False
    p.sections = [SectionSpec("A", 0.0), SectionSpec("B", 8.0, variety=None)]
    from ezmvm.config import SectionVariety
    p.sections[1].variety = SectionVariety(layouts=True)
    shots = build_timeline(p, BEATS, 16.0, REG, catalog=ProbeCatalog()).shots
    assert all(s.pattern is None for s in shots if s.section == 0)
    assert all(s.layout == "triptych" for s in shots if s.section == 1)


def test_wild_card_includes_layouts():
    p = Project()
    p.variety.wild = True
    assert effective_variety(p).layouts and not p.variety.layouts


def test_shape_mix_steers_picks(footage, tmp_path):
    for n in range(4):
        make(tmp_path / f"t{n}.mp4", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=25:d=3")
    fill = PatternFill(project(tmp_path), REG, catalog=ProbeCatalog())
    pats = {p.name: p for p in pt.builtin_patterns()}
    assert fill._mix(pats["Triptych"]) > fill._mix(pats["Full frame"])


def test_library_precedence_and_embedding(footage, library):
    mine = Pattern("Full frame", [PatternStep("split", 1)], description="mine")
    extra = Pattern("Duo", [PatternStep("split", 1)])
    pt.save_library([mine, extra])
    assert library.exists()
    proj = project(footage, patterns=["Duo"])
    av = pt.available(proj)
    assert av["Full frame"].source == "library" and av["Full frame"].pattern.description == "mine"
    assert av["Triptych"].source == "built-in"
    tl = build_timeline(proj, BEATS, 8.0, REG, catalog=ProbeCatalog())
    assert pt.embed_used(proj, tl) == ["Duo"]
    assert pt.available(proj)["Duo"].source == "project"
    pt.save_library([])  # the project keeps its copy
    assert {s.layout for s in build_timeline(proj, BEATS, 8.0, REG, catalog=ProbeCatalog()).shots} == {"split"}


def test_check_catches_bad_patterns():
    bad = Pattern("Bad", [PatternStep("single", 1, ["A"]), PatternStep("single", 1, ["B"]),
                          PatternStep("single", 1, ["A"]), PatternStep("nope", 1)])
    problems = " ".join(pt.check(bad, REG))
    assert "after a break" in problems and "unknown layout" in problems


def test_pinning_a_pattern_shot_keeps_its_carry_over(footage):
    p = project(footage, patterns=["Centre holds, sides alternate"])
    tl = build_timeline(p, BEATS, 8.0, REG, catalog=ProbeCatalog())
    edit.pin_shot(p, tl, 1)
    pinned = p.sections[0].shots[1]
    assert [sl.follow for sl in pinned.slots] == [None, "center", "right"]
    assert p.sections[0].shots[0].transition == "panel_drop"
    tl2 = build_timeline(p, BEATS, 8.0, REG, catalog=ProbeCatalog())
    assert [s.layout for s in tl2.shots[:2]] == ["triptych", "triptych"]
    assert tl2.shots[1].slots[1].clip == tl2.shots[0].slots[1].clip  # the centre still carries over


def test_round_trip(tmp_path):
    p = Project()
    p.variety.patterns = ["Triptych"]
    p.patterns = [Pattern("X", [PatternStep("single", 0.5, ["A"], "fade")], weight=2)]
    save_project(p, tmp_path / "p.toml")
    q = load_project(tmp_path / "p.toml")
    assert q.patterns == p.patterns and q.variety.patterns == ["Triptych"]


# Left-right mirror images. Layouts list their slots left to right, so a step's mirror reverses its roles.
MIRROR_LAYOUTS = {"wide_left": "wide_right", "wide_right": "wide_left"}
MIRROR_TRANSITIONS = {"split_slide": "split_slide_reverse", "split_slide_reverse": "split_slide",
                      "column_cascade": "column_cascade_reverse", "column_cascade_reverse": "column_cascade"}


def _shape(steps):
    """A pattern's steps with roles renamed by first appearance, so A/B/C naming doesn't matter."""
    names: dict[str, str] = {}
    canon = lambda r: names.setdefault(r, chr(ord("A") + len(names))) if r else ""
    return tuple((layout, bars, tuple(canon(r) for r in roles), tr) for layout, bars, roles, tr in steps)


def _steps(pattern, mirrored=False):
    out = []
    for st in pattern.steps:
        roles = list(st.roles) + [""] * (len(REG.get("layouts", st.layout).slots) - len(st.roles))
        if mirrored:
            out.append((MIRROR_LAYOUTS.get(st.layout, st.layout), st.bars, roles[::-1],
                        MIRROR_TRANSITIONS.get(st.transition, st.transition)))
        else:
            out.append((st.layout, st.bars, roles, st.transition))
    return out


def test_every_lopsided_builtin_pattern_has_its_mirror():
    builtins = pt.builtin_patterns()
    shapes = {_shape(_steps(p)): p for p in builtins}
    for p in builtins:
        mirror = shapes.get(_shape(_steps(p, mirrored=True)))
        assert mirror is not None, f"'{p.name}' has no mirrored twin"
        assert mirror.weight == p.weight, f"'{p.name}' and '{mirror.name}' should share the weight"

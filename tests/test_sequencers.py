"""Auto-fill footage: the varied sequencer spreads shots across source videos, deterministically."""

import random
import shutil
from pathlib import Path

import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm.builtin.sequencers import VariedSequencer, source_of
from ezmvm.config import Clip, Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.plugins import SourceClip, default_registry
from ezmvm.timeline import build_timeline

REG = default_registry()


def scenes(source, n, length=3.0):
    return [SourceClip(Path(f"/clips/{source}_scene{k + 1:03d}.mp4"), 0.0, length) for k in range(n)]


def test_source_of_strips_split_suffixes():
    assert source_of(Path("Movie_scene012.mp4")) == "movie"
    assert source_of(Path("Movie_scene012_a.mp4")) == "movie"
    assert source_of(Path("Movie_part03 (2).mp4")) == "movie"
    assert source_of(Path("my_b.mp4")) == "my"  # a manual cut of "my.mp4" looks the same; good enough
    assert source_of(Path("_a.mp4")) == "_a"


def test_no_source_twice_in_a_row_and_all_clips_used_before_repeats():
    clips = scenes("alpha", 6) + scenes("beta", 6) + scenes("gamma", 2)
    shots = VariedSequencer().plan(clips, [1.0] * 14, random.Random(7))
    srcs = [source_of(s.path) for s in shots]
    assert all(a != b for a, b in zip(srcs, srcs[1:]))
    assert len({s.path for s in shots}) == 14  # every clip once before any repeats


def test_recent_window_keeps_three_sources_apart():
    clips = [c for s in "abcd" for c in scenes(s, 5)]
    srcs = [source_of(s.path) for s in VariedSequencer().plan(clips, [1.0] * 20, random.Random(1))]
    assert all(len(set(srcs[i:i + 4])) == 4 for i in range(len(srcs) - 3))


def test_same_seed_same_picks_and_different_seed_differs():
    clips = scenes("alpha", 8) + scenes("beta", 8)
    plan = lambda seed: [(s.path, s.start) for s in VariedSequencer().plan(clips, [1.0] * 12, random.Random(seed))]
    assert plan(3) == plan(3)
    assert plan(3) != plan(4)


def test_respects_length_and_spreads_reuse_of_one_long_clip():
    short, long = SourceClip(Path("/c/a.mp4"), 0, 0.5), SourceClip(Path("/c/b.mp4"), 0, 60)
    shots = VariedSequencer().plan([short, long], [2.0] * 4, random.Random(0))
    assert all(s.path.name == "b.mp4" for s in shots)  # the short clip can't hold a 2 s shot
    starts = sorted(s.start for s in shots)
    assert min(b - a for a, b in zip(starts, starts[1:])) > 2.0  # reuses show different stretches


def _project(base, sections):
    p = Project(base_dir=base, clips=[Clip(f"{s}_scene{k:03d}.mp4") for s in ("alpha", "beta", "gamma")
                                       for k in (1, 2, 3)])
    p.transitions.pool = ["cut"]
    p.beats.min_shot = 0.25
    p.sections = sections
    return p


def test_editing_one_section_leaves_other_sections_footage_alone(media, tmp_path):
    for s in ("alpha", "beta", "gamma"):
        for k in (1, 2, 3):
            shutil.copy(media / "a.mp4", tmp_path / f"{s}_scene{k:03d}.mp4")

    def picks(sections, seed=0):
        p = _project(tmp_path, sections)
        p.sequencer.seed = seed
        tl = build_timeline(p, np.arange(0.0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())
        return [(sh.section, sl.clip.name, round(sl.start, 3)) for sh in tl.shots for sl in sh.slots]

    def secs(chorus_shots):
        return [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0, every=2),
                SectionSpec("Chorus", 4.0, bpm=120, every=2, shots=chorus_shots)]

    before = picks(secs([]))
    after = picks(secs([ShotSpec(beats=2, slots=[SlotSpec(clip="alpha_scene001.mp4")])]))
    verse = lambda ps: [x for x in ps if x[0] == 0]
    assert verse(before) == verse(after)  # the chorus edit didn't touch the verse
    assert [x for x in after if x[0] == 1][0][1] == "alpha_scene001.mp4"  # the placed clip stays
    srcs = [source_of(Path(x[1])) for x in before if x[0] == 0]
    assert all(a != b for a, b in zip(srcs, srcs[1:]))
    assert picks(secs([]), seed=5) != before  # a new seed reshuffles


def test_varied_clips_on_by_default_even_for_projects_saved_as_sequential(media, tmp_path):
    assert Project().variety.clips
    for s in ("alpha", "beta"):
        for k in (1, 2, 3):
            shutil.copy(media / "a.mp4", tmp_path / f"{s}_scene{k:03d}.mp4")
    p = Project(base_dir=tmp_path, clips=[Clip(f"{s}_scene{k:03d}.mp4") for s in ("alpha", "beta") for k in (1, 2, 3)])
    p.transitions.pool = ["cut"]
    p.beats.every, p.beats.min_shot = 1, 0.25
    p.sequencer.name = "sequential"
    srcs = lambda: [source_of(sh.slots[0].clip) for sh in build_timeline(p, np.arange(0, 6, 0.5), 6.0, REG, catalog=ProbeCatalog()).shots]
    assert all(a != b for a, b in zip(srcs(), srcs()[1:]))
    p.variety.clips = False  # back to the saved clip order: alpha_scene001, 002, 003 in a row
    assert srcs()[:3] == ["alpha"] * 3


@pytest.mark.parametrize("seed", range(6))
def test_one_clip_never_shows_in_two_panels_at_once(media, seed):
    """Only one vertical clip for a triptych's two tall sides: the second side gets another clip, not a copy."""
    p = Project(sections=[SectionSpec(name="S", start=0.0, layout="triptych", every=2)])
    p.clips = [Clip(str(media / n)) for n in ("tall.mp4", "a.mp4", "bounce.mp4", "talk.mp4")]
    p.sequencer.seed = seed
    p.beats.min_shot = 0.25
    tl = build_timeline(p, np.arange(0.0, 4.0, 0.5), 4.0, default_registry(), footage=True, catalog=ProbeCatalog())
    for sh in tl.shots:
        shown = [sl.clip for sl in sh.slots]
        assert len(set(shown)) == len(shown) == 3, shown

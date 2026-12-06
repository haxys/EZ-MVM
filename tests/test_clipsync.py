import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm.storage import load_project, project_to_dict, save_project
from ezmvm.clip_analysis import analyse_clip
from ezmvm.clipsync import align, merge_beats
from ezmvm.config import Clip, ClipSyncSettings, Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.media import probe
from ezmvm.plugins import default_registry, pick_peaks
from ezmvm.timeline import build_timeline

REG = default_registry()
GRID = np.arange(0, 4, 0.5)  # 120 BPM, relative to the shot's first frame


def test_align_moves_in_point_onto_a_beat():
    a = align([1.3], GRID, length=2.0, lo=0.0, hi=5.0, hint=0.0)
    assert a.rate == 1.0 and a.hits == 1
    assert abs(a.start - 0.3) < 1e-6  # nearest in-point to the hint that puts 1.3 on a beat


def test_align_keeps_a_good_hint():
    a = align([1.3], GRID, length=2.0, lo=0.0, hi=5.0, hint=0.8)
    assert a.start == 0.8 and a.hits == 1


def test_align_uses_speed_only_to_land_another_beat():
    # 1.08 s apart: no in-point puts both on a 0.5 s grid at normal speed, 108% speed does.
    a = align([1.0, 2.08], GRID, length=2.0, lo=0.0, hi=6.0, hint=0.0)
    assert a.hits == 2 and abs(a.rate - 1.08) < 1e-3
    b = align([1.0, 2.08], GRID, length=2.0, lo=0.0, hi=6.0, hint=0.0, max_speed=0.0)
    assert b.rate == 1.0 and b.hits == 1
    c = align([1.0, 2.5], GRID, length=2.0, lo=0.0, hi=6.0, hint=0.0)
    assert c.rate == 1.0 and c.hits == 2  # already on the grid: no speed change


def test_align_respects_trim_and_footage_needed():
    a = align([1.3, 4.2], GRID, length=2.0, lo=1.0, hi=3.5, hint=1.0)
    assert 1.0 <= a.start <= 1.5 + 1e-9  # start + 2 s of footage must fit before 3.5
    assert a.hits == 1


def test_align_prefers_no_offbeat_impacts():
    # Two impacts 0.25 s apart: one of them must land off the full grid; the half-beat counts partly.
    a = align([1.0, 1.25], GRID, length=2.0, lo=0.0, hi=5.0, hint=0.0)
    assert a.hits == 1 and a.half_hits == 1 and a.misses == 0


def test_pick_peaks_and_merge():
    t = np.arange(0, 3, 1 / 30)
    s = np.zeros_like(t)
    s[[15, 45, 47, 75]] = [1.0, 0.8, 0.5, 0.9]
    assert pick_peaks(t, s) == [0.5, 1.5, 2.5]
    assert merge_beats([0.5, 2.0], [0.52, 1.0]) == [0.5, 1.0, 2.0]


def test_motion_detector_finds_reversals(media):
    curve, beats = analyse_clip(media / "bounce.mp4")
    assert len(beats) >= 6
    for b in beats:
        assert min(abs(b - k * 0.5) for k in range(1, 8)) <= 1 / 30 + 1e-6, beats
    assert curve.snap(0.62) == pytest.approx(0.5, abs=0.04)  # a late tap moves back onto the impact
    assert curve.snap(0.25) == 0.25  # nothing there: the tap stays


def _project(media, sync=None):
    p = Project(base_dir=media, clips=[Clip("a.mp4", beats=[1.3])])
    p.beats.min_shot = 0.25
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=4, slots=[SlotSpec(clip="a.mp4", start=0.0, sync=sync)])])]
    return p


def test_timeline_syncs_marked_clips(media):
    tl = build_timeline(_project(media), np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog())
    slot = tl.shots[0].slots[0]
    assert slot.beat_hits == 1
    out_time = tl.shots[0].start + (1.3 - slot.start) / slot.rate
    assert min(abs(out_time - b) for b in tl.beats) < 0.06

    off = build_timeline(_project(media, sync=False), np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog())
    assert off.shots[0].slots[0].start == 0.0 and off.shots[0].slots[0].beat_hits == 0

    p = _project(media)
    p.clip_sync.enabled = False
    assert build_timeline(p, np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog()).shots[0].slots[0].start == 0.0


def test_generated_slots_are_synced_too(media):
    p = Project(base_dir=media, clips=[Clip("a.mp4", beats=[0.7, 2.2, 3.7])])
    p.beats.min_shot = 0.25
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0, every=4)]
    tl = build_timeline(p, np.array([]), 6.0, REG, footage=True, catalog=ProbeCatalog())
    assert all(s.slots[0].beat_hits >= 1 for s in tl.shots[:-1])


def test_config_round_trip(media, tmp_path):
    p = _project(media, sync=False)
    p.clip_sync = ClipSyncSettings(max_speed=0.05)
    save_project(p, tmp_path / "p.toml")
    text = (tmp_path / "p.toml").read_text()
    assert "beats = [" in text and "sync = false" in text
    back = load_project(tmp_path / "p.toml")
    assert back.clips[0].beats == [1.3]
    assert back.clip_sync.max_speed == 0.05
    assert back.sections[0].shots[0].slots[0].sync is False
    assert "clip_sync" not in project_to_dict(Project()) and "sync" not in str(project_to_dict(_project(media))["sections"])


def test_speed_change_renders_exact_length(media, tmp_path):
    import threading

    from ezmvm.render import Executor, Renderer
    from ezmvm.timeline import Slot, TimelineShot

    p = Project(base_dir=media)
    p.output.width, p.output.height, p.output.fps = 160, 90, 24
    r = Renderer(p)
    shot = TimelineShot(0.0, 2.0, 0, "single", [Slot(media / "a.mp4", 0.5, "a", "#000", rate=1.08)], None)
    tmp_path.mkdir(exist_ok=True)
    job = r.shot_job(0, shot)
    Executor(tmp_path, None, threading.Event()).run(job)
    assert abs(probe(tmp_path / job.output).duration - 2.0) < 0.1


def test_max_shift_keeps_shots_apart():
    # A long clip with one great moment far from the hint: stay local instead of jumping there.
    visual = [1.0, 1.5, 2.0, 2.5, 30.2]
    far = align(visual, GRID, length=2.0, lo=0.0, hi=60.0, hint=29.0)
    near = align(visual, GRID, length=2.0, lo=0.0, hi=60.0, hint=29.0, max_shift=2.0)
    assert far.hits > near.hits and abs(near.start - 29.0) <= 2.0 and near.hits == 1


def test_avoid_reusing_the_same_moment():
    visual = [1.0, 1.5, 3.0]
    first = align(visual, GRID, length=2.0, lo=0.0, hi=10.0, hint=1.0)
    again = align(visual, GRID, length=2.0, lo=0.0, hi=10.0, hint=1.0, avoid=[first.start])
    assert abs(again.start - first.start) >= 1.0


def test_single_beat_clip_is_never_retimed_and_prefers_a_major_beat():
    # One marked beat: shift only, never speed. Major beats at 0 and 2 (bars of 4 at 120 BPM).
    a = align([5.3], GRID, length=4.0, lo=0.0, hi=20.0, hint=4.0, strong=[0.0, 2.0])
    assert a.rate == 1.0 and a.hits == 1 and a.strong_hits == 1
    assert abs((5.3 - a.start) - 2.0) < 1e-6 or abs(5.3 - a.start) < 1e-6
    # Without major beats it takes the nearest beat instead.
    b = align([5.3], GRID, length=4.0, lo=0.0, hi=20.0, hint=4.0)
    assert b.strong_hits == 0 and abs(b.start - 3.8) < 1e-6
    # Even when a speed change would be free (max_speed set), one beat never retimes the clip.
    assert align([5.3], GRID, length=4.0, lo=0.0, hi=20.0, hint=4.0, max_speed=0.5).rate == 1.0


def test_two_beats_prefer_the_major_beat_too():
    a = align([1.0, 1.5], GRID, length=4.0, lo=0.0, hi=20.0, hint=0.0, strong=[0.0, 2.0])
    assert a.hits == 2 and a.strong_hits == 1


def test_timeline_lands_single_beats_on_bar_starts(media):
    p = Project(base_dir=media, clips=[Clip("a.mp4", beats=[2.3])])
    p.beats.min_shot = 0.25
    p.transitions.pool = ["cut"]
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=8, slots=[SlotSpec(clip="a.mp4", start=0.0)])])]  # one 4 s shot = two bars
    tl = build_timeline(p, np.array([]), 8.0, REG, footage=True, catalog=ProbeCatalog())
    slot = tl.shots[0].slots[0]
    landed = tl.shots[0].start + (2.3 - slot.start)
    assert slot.rate == 1.0 and min(abs(landed - b) for b in (0.0, 2.0)) < 1e-6


@pytest.mark.parametrize("ratio", [2.0, 2.1, 1.9])
def test_a_fast_clip_lands_every_other_marked_beat(ratio):
    # Eight impacts in the time of four song beats: 1:1 would mean playing at half speed, far past the
    # limit, so every other impact lands on a beat (and the ones between on the half beats).
    visual = [10.0 + 0.5 / ratio * k for k in range(8)]
    a = align(visual, [0.0, 0.5, 1.0, 1.5], length=2.0, lo=0.0, hi=30.0, hint=10.0, max_speed=0.1)
    assert a.hits == 4 and a.misses == 0 and abs(a.rate - 1.0) <= 0.1


@pytest.mark.parametrize("ratio", [0.5, 0.53, 0.47])
def test_a_slow_clip_lands_its_marked_beats_on_every_other_beat(ratio):
    visual = [10.0 + 0.5 / ratio * k for k in range(4)]
    a = align(visual, [0.0, 0.5, 1.0, 1.5], length=2.0, lo=0.0, hi=30.0, hint=10.0, max_speed=0.1)
    assert a.hits == 2 and a.misses == 0 and abs(a.rate - 1.0) <= 0.1

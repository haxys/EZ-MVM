"""Shot effects: speed ramp (fast into a beat, slow-mo after), beat warp and beat pulse."""

import subprocess

import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm.storage import project_from_dict, project_to_dict
from ezmvm.config import Clip, EffectSpec, Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.effects import atempo_chain, make, setpts_expr
from ezmvm.media import ffmpeg_exe, probe
from ezmvm.plugins import EffectContext, Segment, TimeMap, default_registry
from ezmvm.render import clip_sounds, render, render_animatic
from ezmvm.timeline import build_timeline, describe

from conftest import make as make_media

REG = default_registry()
RAMP = EffectSpec("speed_ramp", {"fast": 2.0, "slow": 0.5})


@pytest.fixture(scope="module")
def clock(media):
    """A clip whose brightness tells the time: luma 16 + 40*t over 5 s (so t = (Y-16)/40)."""
    return make_media(media / "clock.mp4", "-f", "lavfi", "-i",
                      "color=c=black:s=64x36:r=50:d=5,format=gray,geq=lum='16+40*T'",
                      "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv444p")


def _project(media, shots, section_effects=None, **clip_kw):
    p = Project(base_dir=media, clips=[Clip("clock.mp4", **clip_kw)])
    p.audio.path = "song.wav"
    p.audio.fade_out = 0.0
    p.beats.min_shot = 0.25
    p.transitions.pool = ["cut"]
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=shots, effects=section_effects)]
    return p


def _timeline(p):
    return build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())


def _luma(path, t):
    raw = subprocess.run([ffmpeg_exe(), "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).astype(float)


# ----------------------------------------------------------------------------- config
def test_effects_round_trip_and_inherit(media, clock):
    p = _project(media, [ShotSpec(beats=4, effects=[RAMP]), ShotSpec(beats=4, effects=[]), ShotSpec(beats=4)],
                 section_effects=[EffectSpec("pulse", {"on": "major"})])
    d = project_to_dict(p)
    sec = d["sections"][0]
    assert sec["effects"] == [{"type": "pulse", "on": "major"}]
    assert sec["shots"][0]["effects"] == [{"type": "speed_ramp", "fast": 2.0, "slow": 0.5}]
    assert sec["shots"][1]["effects"] == []          # explicit "none" survives
    assert "effects" not in sec["shots"][2]          # inherits
    q = project_from_dict(d, base_dir=media)
    assert q.sections == p.sections
    tl = _timeline(q)
    assert [[e.type for e in s.effects] for s in tl.shots] == [["speed_ramp"], [], ["pulse"], ["pulse"]]
    assert "fx: pulse" in describe(tl)


def test_unknown_effect_fails_early(media, clock):
    p = _project(media, [ShotSpec(beats=4, effects=[EffectSpec("warp_drive")])])
    with pytest.raises(LookupError, match="warp_drive"):
        _timeline(p)


def test_bad_option_is_explained():
    with pytest.raises(ValueError, match="land"):
        make(EffectSpec("speed_ramp", {"land": "sideways"}), REG).option("land")
    with pytest.raises(ValueError, match="slow"):
        make(EffectSpec("speed_ramp", {"slow": 3}), REG).option("slow")


# ----------------------------------------------------------------------------- speed ramp
def _ctx(length=2.0, beats=(0.0, 0.5, 1.0, 1.5), strong=(0.0,), incoming=0.0):
    return EffectContext(64, 36, 25, length, length, beats, strong, incoming)


def test_ramp_lands_marked_beat_on_middle_beat():
    ramp = make(RAMP, REG)
    tm = ramp.retime(_ctx(), visual=[0.7, 2.6], lo=0.0, hi=5.0, hint=0.0)
    assert tm.landing == 1.0                       # interior beats 0.5, 1.0, 1.5: the middle one
    assert tm.source_at(1.0) == pytest.approx(2.6)  # 2.6 fits (needs 2 s before, 0.5 s after); 0.7 doesn't
    assert tm.start == pytest.approx(0.6)
    assert tm.source_at(2.0) == pytest.approx(3.1)


def test_ramp_landing_choices_and_short_shots():
    def land(choice, **kw):
        return make(EffectSpec("speed_ramp", {"land": choice}), REG).landing(_ctx(**kw))
    assert land("first") == 0.5 and land("last") == 1.5
    assert land("major", length=4.0, beats=tuple(np.arange(0, 4, 0.5)), strong=(0.0, 2.0)) == 2.0
    assert land("middle", incoming=0.6) == 1.0     # beats hidden by the incoming transition don't count
    assert make(RAMP, REG).retime(_ctx(length=0.5, beats=(0.0,)), [1.0], 0, 5, 0) is None


def test_ramp_without_marked_beats_keeps_in_point_where_possible():
    tm = make(RAMP, REG).retime(_ctx(), visual=[], lo=0.0, hi=5.0, hint=1.0)
    assert tm.start == pytest.approx(1.0)
    tm = make(RAMP, REG).retime(_ctx(), visual=[], lo=0.0, hi=3.0, hint=1.0)
    assert tm.source_at(2.0) == pytest.approx(3.0)  # pulled back so the footage doesn't run out
    assert tm.start == pytest.approx(0.5)


def test_setpts_expression_switches_at_the_landing():
    tm = TimeMap((Segment(0.0, 0.6, 2.0), Segment(1.0, 2.6, 0.5)))
    expr = setpts_expr(tm)  # FFmpeg evaluates it; the render test below checks the frames
    assert expr.count("if(") == 1 and "lt(((PTS-STARTPTS)*TB),2.00000)" in expr
    assert tm.span(2.0) == pytest.approx(2.5)


def test_atempo_chain_reaches_slow_speeds():
    chain = atempo_chain(0.4)
    vals = [float(x.split("=")[1]) for x in chain.split(",")]
    assert all(0.5 <= v <= 100 for v in vals) and np.prod(vals) == pytest.approx(0.4)
    assert atempo_chain(1.0) == "anull"


def test_ramp_on_timeline_and_render_follows_the_map(media, clock, tmp_path):
    # Clock clip "marked" at 2.6 s; a 4-beat (2 s) shot lands it on the middle beat (1.0 s).
    p = _project(media, [ShotSpec(beats=4, effects=[RAMP], slots=[SlotSpec(clip="clock.mp4")])], beats=[2.6])
    p.audio.end = 2.0
    tl = _timeline(p)
    slot = tl.shots[0].slots[0]
    assert slot.time_map is not None and slot.time_map.landing == 1.0
    assert slot.time_map.source_at(1.0) == pytest.approx(2.6)
    assert "ramp x2.00→x0.50" in describe(tl)

    p.output.path = str(tmp_path / "ramp.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset, p.output.crf = 64, 36, 25, "ultrafast", 0
    out = render(p)
    assert abs(probe(out).duration - 2.0) < 0.1
    for t in (0.2, 0.8, 1.0, 1.4, 1.8):
        want = slot.time_map.source_at(t)
        got = (_luma(out, t).mean() - 16) / 40
        assert got == pytest.approx(want, abs=0.1), t


@pytest.mark.parametrize("smooth", ["blend", "motion"])
def test_smoothed_ramp_with_clip_sound_renders(media, clock, tmp_path, smooth):
    ramp = EffectSpec("speed_ramp", {"fast": 2.0, "slow": 0.4, "smooth": smooth})
    p = _project(media, [ShotSpec(beats=4, effects=[ramp], slots=[SlotSpec(clip="talk.mp4", audio=True)])])
    p.clips = [Clip("talk.mp4", beats=[2.5])]
    p.audio.end = 2.0
    tl = _timeline(p)
    sounds = clip_sounds(tl)
    assert len(sounds) == 1 and sounds[0].time_map is not None
    p.output.path = str(tmp_path / f"ramp_{smooth}.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset = 64, 36, 25, "ultrafast"
    info = probe(render(p))
    assert info.has_audio and abs(info.duration - 2.0) < 0.1


# ----------------------------------------------------------------------------- beat warp
WARP = EffectSpec("beat_warp")


def _warp(visual, hint=0.0, lo=0.0, hi=20.0, limit=None, ease=0.0, **kw):
    spec = EffectSpec("beat_warp", {"ease": ease, **({"limit": limit} if limit else {})})
    return make(spec, REG).retime(_ctx(**kw), visual, lo, hi, hint)


def test_warp_lands_every_marked_beat_of_a_slower_dancer():
    # The dancer steps every 0.6 s; the song beats every 0.5 s. Each step lands on a beat at 120% speed.
    tm = _warp([1.0 + 0.6 * k for k in range(8)], hint=0.95, length=2.0)
    assert tm.anchors == (0.0, 0.5, 1.0, 1.5)
    assert [s.speed for s in tm.segments] == [1.2]
    assert tm.start == pytest.approx(1.0)        # skipped ahead to the step nearest where the shot started
    for t, want in zip(tm.anchors, (1.0, 1.6, 2.2, 2.8)):
        assert tm.source_at(t) == pytest.approx(want)


def test_warp_varies_speed_per_beat_for_uneven_steps():
    marks = [2.0, 2.45, 3.05, 3.5]               # gaps 0.45, 0.6, 0.45 on 0.5 s beats
    tm = _warp(marks, hint=2.0, length=2.0)
    assert tm.anchors == (0.0, 0.5, 1.0, 1.5)
    assert [tm.source_at(t) for t in tm.anchors] == pytest.approx(marks)
    assert [s.speed for s in tm.segments] == pytest.approx([0.9, 1.2, 0.9])
    assert tm.source_at(2.0) == pytest.approx(3.95)  # the last speed carries on to the end of the shot


def test_warp_lands_every_other_step_of_a_double_time_dancer():
    # Eight steps in the time of four song beats: 1:1 would be 50% speed, past the 75% limit, so every
    # other step lands on a beat at about normal speed.
    tm = _warp([1.0 + 0.27 * k for k in range(8)], hint=1.0, length=2.0)
    assert tm.anchors == (0.0, 0.5, 1.0, 1.5)
    assert [s.speed for s in tm.segments] == pytest.approx([1.08])


def test_warp_lands_a_half_time_dancer_on_every_other_beat():
    tm = _warp([1.0 + 0.9 * k for k in range(4)], hint=1.0, length=2.0)
    assert tm.anchors == (0.0, 1.0)
    assert [s.speed for s in tm.segments] == pytest.approx([0.9])


@pytest.mark.parametrize("ease", [0.25, 0.5, 1.0])
def test_eased_warp_glides_between_speeds_and_still_lands_every_beat(ease):
    marks = [2.0, 2.45, 3.05, 3.5]               # hard steps would be 0.9x, 1.2x, 0.9x
    tm = _warp(marks, hint=2.0, length=2.0, ease=ease)
    assert tm.anchors == (0.0, 0.5, 1.0, 1.5)
    assert [tm.source_at(t) for t in tm.anchors] == pytest.approx(marks, abs=1e-4)
    assert tm.source_at(2.0) == pytest.approx(3.95, abs=1e-4)
    speeds = [s.speed for s in tm.segments]
    assert len(speeds) > 3 and all(0.75 <= v <= 1.33 for v in speeds)
    # No step is anywhere near the 0.3x jump of the hard version.
    assert max(abs(a - b) for a, b in zip(speeds, speeds[1:])) < (0.2 if ease < 0.5 else 0.08)  # one step a frame at 25 fps
    assert all(b.at > a.at and b.src > a.src for a, b in zip(tm.segments, tm.segments[1:]))


def test_eased_warp_eases_less_rather_than_break_the_speed_limit():
    marks = [2.0, 2.4, 3.0, 3.4]                 # 0.8x, 1.2x, 0.8x with a 1.25 limit
    tm = _warp(marks, hint=2.0, length=2.0, ease=1.0, limit=1.25)
    assert [tm.source_at(t) for t in tm.anchors] == pytest.approx(marks, abs=1e-4)
    assert all(0.8 - 1e-6 <= s.speed <= 1.25 + 1e-6 for s in tm.segments)


def test_warp_skips_marks_out_of_reach_of_the_speed_limit():
    # 2.1 would need 20% speed from 2.0; it is skipped and still lands everything else.
    tm = _warp([2.0, 2.1, 2.5, 3.0, 3.5], hint=2.0, length=2.0)
    assert tm.anchors == (0.0, 0.5, 1.0, 1.5) and tm.segments == (Segment(0.0, 2.0, 1.0),)
    # Steps twice as far apart as the beats: beyond 1.33x, so each lands on every other beat instead.
    tm = _warp([2.0, 3.0, 4.0], hint=2.0, length=2.0)
    assert tm.anchors == (0.0, 1.0) and tm.segments == (Segment(0.0, 2.0, 1.0),)
    tm = _warp([2.0, 3.0, 4.0], hint=2.0, length=2.0, limit=2.0)
    assert tm.anchors == (0.0, 0.5, 1.0) and tm.segments[0].speed == 2.0


def test_warp_first_beat_after_the_incoming_transition():
    tm = _warp([1.0 + 0.5 * k for k in range(6)], hint=0.0, incoming=0.6, length=2.0)
    assert tm.anchors[0] == 1.0                  # 0.0 and 0.5 are under the transition
    assert tm.source_at(1.0) == pytest.approx(1.0) and tm.start == pytest.approx(0.0)


def test_warp_slows_the_lead_in_when_footage_runs_short():
    # The first visible beat is 1.0 s in, but the clip has only 0.9 s before its marked beat.
    tm = _warp([0.9, 1.4, 1.9, 2.4], hint=0.0, lo=0.0, incoming=0.6, length=2.0)
    assert tm.start == pytest.approx(0.0) and tm.segments[0].speed == pytest.approx(0.9)
    assert tm.source_at(1.0) == pytest.approx(0.9)


def test_warp_falls_back_without_marks_or_room():
    assert _warp([]) is None
    assert _warp([5.0], hi=5.0, length=2.0) is None   # nothing after the beat to fill the shot
    with pytest.raises(ValueError):
        make(EffectSpec("beat_warp", {"limit": 5}), REG).option("limit")


def test_warp_on_timeline_and_render_follows_the_map(media, clock, tmp_path):
    from ezmvm.app.shot_notes import slot_notes
    marks = [0.4 + 0.6 * k for k in range(7)]  # the clock clip "dances" every 0.6 s
    p = _project(media, [ShotSpec(beats=4, effects=[WARP], slots=[SlotSpec(clip="clock.mp4")])], beats=marks)
    p.audio.end = 2.0
    tl = _timeline(p)
    slot = tl.shots[0].slots[0]
    tm = slot.time_map
    assert tm is not None and tm.anchors == (0.0, 0.5, 1.0, 1.5) and slot.beat_hits == 4
    assert "warp 4 beats x1.20..x1.20" in describe(tl)
    assert slot_notes(p, slot) == [f"Beat warp: 4 marked beats on the beat; plays from {tm.start:.2f}s at 120% speed"]

    p.output.path = str(tmp_path / "warp.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset, p.output.crf = 64, 36, 25, "ultrafast", 0
    out = render(p)
    assert abs(probe(out).duration - 2.0) < 0.1
    for t in (0.2, 0.5, 1.0, 1.5, 1.8):
        assert (_luma(out, t).mean() - 16) / 40 == pytest.approx(tm.source_at(t), abs=0.1), t


def test_eased_warp_renders_beats_on_time_with_clip_sound(media, clock, tmp_path):
    marks = [0.5, 0.95, 1.55, 2.0, 2.6]          # uneven steps: speeds change at every beat
    warp = EffectSpec("beat_warp", {"ease": 0.5})
    p = _project(media, [ShotSpec(beats=4, effects=[warp], slots=[SlotSpec(clip="clock.mp4")])], beats=marks)
    p.audio.end = 2.0
    tl = _timeline(p)
    tm = tl.shots[0].slots[0].time_map
    assert len(tm.segments) > 4 and len(tm.anchors) == 4
    p.output.path = str(tmp_path / "warp_eased.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset, p.output.crf = 64, 36, 25, "ultrafast", 0
    out = render(p)
    assert [tm.source_at(t) for t in tm.anchors] == pytest.approx(marks[:4], abs=1e-3)
    for t in tm.anchors + (0.3, 1.8):
        assert (_luma(out, t).mean() - 16) / 40 == pytest.approx(tm.source_at(t), abs=0.1), t

    # The clip's own sound follows the same curve, in the render and in the animatic.
    p = _project(media, [ShotSpec(beats=4, effects=[warp], slots=[SlotSpec(clip="talk.mp4", audio=True)])])
    p.clips = [Clip("talk.mp4", beats=marks)]
    p.audio.end = 2.0
    sounds = clip_sounds(_timeline(p))
    assert len(sounds) == 1 and sounds[0].time_map is not None and len(sounds[0].time_map.segments) > 4
    p.output.path = str(tmp_path / "warp_sound.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset = 64, 36, 25, "ultrafast"
    for path in (render(p), render_animatic(p)):
        info = probe(path)
        assert info.has_audio and abs(info.duration - 2.0) < 0.1


# ----------------------------------------------------------------------------- pulse
def test_pulse_times():
    ctx = _ctx(beats=(0.0, 0.5, 1.0, 1.5), strong=(0.0,))
    assert make(EffectSpec("pulse"), REG).times(ctx) == [0.0, 0.5, 1.0, 1.5]
    assert make(EffectSpec("pulse", {"on": "major"}), REG).times(ctx) == [0.0]
    assert len(make(EffectSpec("pulse", {"on": "half"}), REG).times(ctx)) == 7


def test_pulse_flashes_on_beats_and_leaves_the_rest_alone(media, tmp_path):
    def shot(effects):
        p = Project(base_dir=media)
        p.audio.path = "song.wav"
        p.audio.end = 2.0
        p.beats.min_shot = 0.25
        p.sections = [SectionSpec("A", 0.0, bpm=60, first_beat=0.0, shots=[
            ShotSpec(beats=2, effects=effects, slots=[SlotSpec(clip="a.mp4", sync=False)])])]
        p.output.path = str(tmp_path / f"pulse_{len(effects)}.mp4")
        p.output.width, p.output.height, p.output.fps, p.output.preset, p.output.crf = 160, 90, 25, "ultrafast", 0
        return render(p)

    plain, pulsed = shot([]), shot([EffectSpec("pulse", {"opacity": 0.8, "zoom": 0.3, "decay": 0.3})])
    assert abs(probe(pulsed).duration - 2.0) < 0.1
    diff = lambda t: np.abs(_luma(plain, t) - _luma(pulsed, t)).mean()  # noqa: E731
    assert diff(1.08) > 4 * max(diff(0.6), 0.5)   # just after the beat at 1 s: the zoomed copy shows
    assert diff(1.6) < 2.0                         # long after it: back to the plain clip


def test_ramp_then_follow_continues_in_slow_motion(media, clock, tmp_path):
    """A slot following a ramped slot picks up where the ramp ends, at its slow speed; a ramp never
    breaks a follow (the follower stays continuous)."""
    p = _project(media, [
        ShotSpec(beats=4, layout="split", effects=[RAMP],
                 slots=[SlotSpec(clip="clock.mp4", audio=True), SlotSpec(clip="a.mp4", sync=False)]),
        ShotSpec(beats=2, layout="triptych", effects=[RAMP], slots=[SlotSpec(follow="left")]),
    ], beats=[2.6])
    p.audio.end = 3.0
    tl = _timeline(p)
    first, nxt = tl.shots[0].slots[0], tl.shots[1].slots[0]
    assert first.time_map is not None and nxt.follows == 0
    assert nxt.clip == first.clip
    assert nxt.start == pytest.approx(first.time_map.source_at(2.0))
    assert [s.speed for s in nxt.time_map.segments] == [0.5]
    assert "...clock.mp4" in describe(tl)

    p.output.path = str(tmp_path / "ramp_follow.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset, p.output.crf = 96, 36, 25, "ultrafast", 0
    out = render(p)
    assert abs(probe(out).duration - 3.0) < 0.1


# ----------------------------------------------------------------------------- pop and shake
def _one_shot(media, tmp_path, effects, name):
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.audio.end = 2.0
    p.beats.min_shot = 0.25
    p.sections = [SectionSpec("A", 0.0, bpm=60, first_beat=0.0, shots=[
        ShotSpec(beats=2, effects=effects, slots=[SlotSpec(clip="a.mp4", sync=False)])])]
    p.output.path = str(tmp_path / f"{name}.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset, p.output.crf = 160, 90, 25, "ultrafast", 0
    return p


def _ffexpr(expr, var, t):
    """Evaluate a simple FFmpeg expression (if/lt/pow/max) in Python."""
    funcs = {"iff": lambda c, a, b: a if c else b, "lt": lambda a, b: a < b, "pow": pow, "max": max}
    return eval(expr.replace("if(", "iff(").replace(var, repr(t)), funcs)


def test_pop_envelope_peaks_on_the_beat_and_falls_like_a_drop():
    env = make(EffectSpec("beat_pop", {"fall": 0.4}), REG).envelope("it", [1.0])
    at = lambda t: _ffexpr(env, "it", t)  # noqa: E731
    assert at(0.9) == 0 and at(1.0) == 1.0          # nothing before the beat, full size on it
    assert at(1.1) > 0.9 > at(1.2) > 0.7 > at(1.3)  # starts slowly, then speeds up
    assert at(1.45) == 0                            # landed
    bouncy = make(EffectSpec("beat_pop", {"fall": 0.4, "bounce": 0.5}), REG).envelope("it", [1.0])
    assert _ffexpr(bouncy, "it", 1.6) == pytest.approx(0.25)  # top of the hop: bounce² of the pop
    rising = make(EffectSpec("beat_pop", {"attack": 0.1}), REG).envelope("it", [1.0])
    assert _ffexpr(rising, "it", 1.05) == pytest.approx(0.5)


def test_shake_margin_covers_shift_and_twist():
    ctx = _ctx()
    calm = make(EffectSpec("beat_shake", {"rotate": 0}), REG).margin(ctx)
    assert calm % 2 == 0 and calm >= 0.015 * 36
    assert make(EffectSpec("beat_shake", {"rotate": 3}), REG).margin(ctx) > calm


@pytest.mark.parametrize("effect", [
    EffectSpec("beat_pop", {"amount": 0.3, "fall": 0.3}),
    EffectSpec("beat_shake", {"amount": 0.08, "decay": 0.3}),
])
def test_pop_and_shake_move_the_picture_on_the_beat_and_settle(media, tmp_path, effect):
    plain = render(_one_shot(media, tmp_path, [], "plain"))
    moved = render(_one_shot(media, tmp_path, [effect], effect.type))
    assert abs(probe(moved).duration - 2.0) < 0.1
    diff = lambda t: np.abs(_luma(plain, t) - _luma(moved, t)).mean()  # noqa: E731
    assert diff(1.04) > 4 * max(diff(0.7), 0.5)   # just after the beat at 1 s: the picture moved
    assert diff(1.7) < 2.0                        # well after it: back to the plain clip


def test_pop_and_shake_in_the_animatic(media, tmp_path):
    p = _one_shot(media, tmp_path, [EffectSpec("beat_pop"), EffectSpec("beat_shake")], "animatic")
    out = render_animatic(p)
    assert abs(probe(out).duration - 2.0) < 0.15


def test_cli_lists_every_effect_with_its_options(capsys):
    from ezmvm.cli import main
    assert main(["effects"]) == 0
    out = capsys.readouterr().out
    for name in REG.names("effects"):
        assert f"{name}:" in out
    assert "bounce" in out and "rotate" in out
    assert main(["effects", "beat_shake"]) == 0
    assert "beat_pop" not in capsys.readouterr().out

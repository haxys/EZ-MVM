"""Shot effects: speed ramp (fast into a beat, slow-mo after) and beat pulse."""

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

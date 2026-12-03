import subprocess

import numpy as np
import pytest

from ezmvm.config import Clip, CreditsSettings, Project
from ezmvm.credits import MIN_READ_SECONDS, READ_SECONDS, plan_credits
from ezmvm.media import ffmpeg_exe, probe
from ezmvm.render import render_animatic


def test_auto_duration_scrolls_at_reading_speed():
    c = CreditsSettings(lines=[f"Name {i}" for i in range(40)], fontsize=48)
    plan = plan_credits(c, 1080, 1080, 60.0)
    assert plan.duration > 20  # a long list gets the time it needs
    assert abs(plan.read_seconds - READ_SECONDS) < 0.05
    assert not plan.too_fast
    # The animatic (smaller frame) runs the same length.
    assert abs(plan_credits(c, 360, 1080, 60.0).duration - plan.duration) < 0.1


def test_fixed_duration_fits_the_list_and_flags_unreadable_speed():
    c = CreditsSettings(lines=[f"Name {i}" for i in range(40)], duration=6.0)
    plan = plan_credits(c, 1080, 1080, 60.0)
    assert plan.duration == 6.0
    # Last line leaves the top exactly at the end.
    assert abs(plan.line_window(39)[1] - 6.0) < 1e-6 or plan.line_window(39)[1] == 6.0
    assert plan.too_fast and plan.read_seconds < MIN_READ_SECONDS


def test_overlap_ends_with_the_video_and_never_overruns_it():
    c = CreditsSettings(lines=["a", "b"], duration=5.0, placement="overlap")
    plan = plan_credits(c, 720, 720, 30.0)
    assert (plan.start, plan.duration) == (25.0, 5.0)
    plan = plan_credits(CreditsSettings(lines=["a"], duration=50.0, placement="overlap"), 720, 720, 30.0)
    assert plan.shortened and (plan.start, plan.duration) == (0.0, 30.0)


def test_static_card_keeps_the_old_behaviour():
    plan = plan_credits(CreditsSettings(lines=["a", "b"], scroll=False), 720, 720, 30.0)
    assert plan.speed == 0 and plan.duration == 6.0


def test_bad_credit_settings_are_reported():
    p = Project(credits=CreditsSettings(placement="sideways", dim=2, background="missing.png"))
    problems = "\n".join(p.validate())
    assert "placement" in problems and "dim" in problems and "missing.png" in problems
    assert "missing.png" not in "\n".join(p.validate(animatic=True))


def _frame(path, t, w, h):
    raw = subprocess.run([ffmpeg_exe(), "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w).astype(float)


def _text_rows(frame):
    """Mean row of the bright (text) pixels."""
    ys, _ = np.nonzero(frame > 200)
    return ys.mean() if len(ys) else None


def _project(media, tmp_path, **credits):
    p = Project(base_dir=media, clips=[Clip("a.mp4")])
    p.audio.path = "song.wav"
    p.audio.end = 4.0
    p.animatic.path = str(tmp_path / "anim.mp4")
    p.credits = CreditsSettings(lines=["Edited by", "Somebody", "", "Thanks", "Everyone"], fontsize=60, **credits)
    return p


def test_appended_credits_scroll_up(media, tmp_path):
    p = _project(media, tmp_path, duration=3.0)
    out = render_animatic(p)
    info = probe(out)
    assert abs(info.duration - 7.0) < 0.15
    early, late = _frame(out, 5.0, 640, 360), _frame(out, 6.0, 640, 360)
    assert _text_rows(late) < _text_rows(early) - 40  # moved up


def test_overlapping_credits_keep_the_length_and_darken_the_footage(media, tmp_path):
    from ezmvm.config import SectionSpec
    p = _project(media, tmp_path, duration=2.0, placement="overlap", dim=0.8)
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, every=4)]
    out = render_animatic(p)
    assert abs(probe(out).duration - 4.0) < 0.1
    before, during = _frame(out, 1.0, 640, 360), _frame(out, 3.6, 640, 360)
    dark = during < 200  # ignore the text itself
    assert during[dark].mean() < before.mean() * 0.6
    assert _text_rows(during) is not None


def test_appended_credits_over_an_image(media, tmp_path):
    p = _project(media, tmp_path, duration=1.0, background="logo.png")
    p.output.path = str(tmp_path / "img.mp4")
    out = render_animatic(p)
    assert abs(probe(out).duration - 5.0) < 0.15

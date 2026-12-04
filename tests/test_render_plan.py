"""Render planning without FFmpeg: the renderer describes its runs as jobs; only the Executor runs them."""

import threading

import numpy as np
import pytest

from ezmvm.choreography import Project
from ezmvm.footage import InMemoryCatalog
from ezmvm.plugins import default_registry
from ezmvm.render import Executor, FFmpegJob, Renderer
from ezmvm.timeline import Slot, TimelineShot, build_timeline


@pytest.fixture(autouse=True)
def _no_user_patterns(monkeypatch, tmp_path):
    monkeypatch.setenv("EZMVM_PATTERNS", str(tmp_path / "no-library.toml"))


def animatic(tmp_path) -> Renderer:
    p = Project(base_dir=tmp_path)
    p.animatic.width, p.animatic.height, p.animatic.fps = 160, 90, 12
    r = Renderer(p, animatic=True)
    r.font = "font.ttf"  # as if copied into the work folder
    return r


def test_a_placeholder_shot_plans_its_label_and_reads_no_footage(tmp_path):
    shot = TimelineShot(0.0, 2.0, 0, "single", [Slot(None, 0.0, "Verse 1", "#3b6fd8")], None)
    job = animatic(tmp_path).shot_job(3, shot)
    assert job.output == "shot_0003.mp4" and job.duration == 2.0
    assert "-i" not in job.args  # nothing to read: a colour field with its label
    assert job.files["label_3_0_0.txt"] == "Verse 1"
    assert "textfile=label_3_0_0.txt" in job.files[job.script]
    assert not list(tmp_path.iterdir())  # planning wrote nothing


def test_join_plan_covers_every_frame_once(tmp_path):
    r = animatic(tmp_path)
    r.SEGMENT_SHOTS = 3
    tl = build_timeline(r.p, np.arange(0.02, 16, 0.5), 16.0, default_registry(), footage=False,
                        catalog=InMemoryCatalog({}))
    steps = r.join_plan(tl, [f"shot_{k:04d}.mp4" for k in range(len(tl.shots))], [[] for _ in tl.shots])
    assert len(steps) == -(-len(tl.shots) // 3)
    assert sum(st.frames for st in steps) == round(tl.duration * 12)
    assert all(st.job.script in st.job.files for st in steps)


def test_executor_writes_the_files_then_runs_the_job(tmp_path):
    calls = []

    def runner(args, **kw):
        calls.append((list(args), (kw["cwd"] / "g.txt").read_text()))

    job = FFmpegJob(["-i", "in.mp4"], "out.mp4", 1.0, "g.txt", {"g.txt": "null"}, cached=False)
    assert Executor(tmp_path, None, threading.Event(), runner).run(job) is False
    assert calls == [(["-i", "in.mp4", "out.mp4"], "null")]

"""Characterization tests for the render pipeline: the FFmpeg command lines and filter graphs a render runs
match what they were when the golden was written. They still render for real (later stages read earlier
outputs), but compare the plan, not the pixels, so they pin down behaviour exactly and stay fast."""

import re
from pathlib import Path

import pytest

import ezmvm.render as render_mod
from ezmvm.storage import load_project
from ezmvm.config import Project
from ezmvm.media import ffmpeg_exe, run_ffmpeg

from golden_dump import normalise, read_script

PROJECTS = Path(__file__).parent / "goldens" / "projects"


@pytest.fixture(autouse=True)
def _no_user_patterns(monkeypatch, tmp_path):
    monkeypatch.setenv("EZMVM_PATTERNS", str(tmp_path / "no-library.toml"))


def capture():
    """A runner for the Renderer that records every FFmpeg run (and its filter script), then runs it."""
    runs: list[tuple[str, list[str], str | None]] = []

    def recording(args, **kw):
        cwd = Path(kw.get("cwd") or ".")
        runs.append((str(cwd), list(args), read_script(cwd, list(args))))
        return run_ffmpeg(args, **kw)

    return runs, recording


def plan_text(runs, replacements) -> str:
    out = []
    # Shots render in parallel; order every run by the file it writes so the text is stable.
    for cwd, args, script in sorted(runs, key=lambda r: (r[1][-1], r[1])):
        reps = {cwd: "<work>", **replacements}
        line = normalise(" ".join(args), reps)
        out.append("$ ffmpeg " + line)
        if script is not None:
            out.append(normalise(script, reps).rstrip("\n"))
        out.append("")
    text = "\n".join(out)
    return re.sub(r"\bfont\.(ttf|otf|ttc)\b", "font.<ext>", text)


def load(name: str, media: Path, tmp_path: Path) -> Project:
    p = load_project(PROJECTS / f"{name}.toml")
    p.base_dir = media
    p.output.path = str(tmp_path / "out.mp4")
    p.output.width, p.output.height, p.output.fps, p.output.preset = 320, 180, 12, "ultrafast"
    p.animatic.width, p.animatic.height, p.animatic.fps = 160, 90, 12
    return p


CASES = [
    ("sections_explicit", True),   # animatic: placeholders, burn-ins, layout transitions, effects
    ("layout_changes", False),     # final render: panels, follows, clip sound + ducking
    ("effects_sync", False),       # speed ramp, pulse, synced rates
    ("extras", False),             # intro, watermark, overlapping static credits, padded fit, trimmed song
]


@pytest.mark.parametrize("name,animatic", CASES, ids=[c[0] for c in CASES])
def test_render_plan_matches_golden(name, animatic, media, tmp_path, monkeypatch, golden):
    monkeypatch.setattr(render_mod.Renderer, "SEGMENT_SHOTS", 3)  # exercise segment joins on short edits
    # Content-defined segment bounds hash the source files' stamps, which change with every generated media
    # folder; fixed-size segments keep the plan comparable (test_render_cache covers the content-defined ones).
    fixed = render_mod.Renderer.segments
    monkeypatch.setattr(render_mod.Renderer, "segments", lambda self, tl, keys=None: fixed(self, tl, None))
    p = load(name, media, tmp_path)
    runs, recording = capture()
    render_mod.Renderer(p, animatic=animatic, use_cache=False, workers=1, runner=recording).render()
    reps = {str(media): "<media>", str(tmp_path): "<out>", ffmpeg_exe(): "ffmpeg"}
    golden("render_plans", f"{name}.{'animatic' if animatic else 'render'}.txt", plan_text(runs, reps) + "\n")

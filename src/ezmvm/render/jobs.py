"""Render jobs and the executor that runs them.

The renderer plans each FFmpeg run as an `FFmpegJob`: its arguments, the work files it reads (filter script,
label text) and what it should produce. Planning runs nothing. The `Executor` is the only part that writes
work files, consults the render cache and starts FFmpeg, so a test can run the planner against a recording
or fake runner.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from ..media import FFmpegError, count_frames, run_ffmpeg
from ..render_cache import RenderCache

Runner = Callable[..., None]  # run_ffmpeg's signature: (args, *, cwd, expected_duration, on_progress, cancel)


@dataclass
class FFmpegJob:
    """One FFmpeg run, fully described before it starts."""

    args: list[str]                 # inputs and options; the output name is appended when it runs
    output: str                     # a work file name, or an absolute path for the finished video
    duration: float                 # expected output seconds (progress)
    script: str | None = None       # filter script among `files` (part of the render cache key)
    files: dict[str, str] = field(default_factory=dict)  # work files it reads, written just before it runs
    cached: bool = True             # look it up in, and store it to, the render cache


class Executor:
    """Runs jobs in one work folder, through the render cache."""

    def __init__(self, work: Path, cache: RenderCache | None, cancel: threading.Event,
                 runner: Runner | None = None) -> None:
        self.work = work
        self.cache = cache
        self.cancel = cancel
        self.runner = runner or run_ffmpeg

    def write(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            (self.work / name).write_text(text, encoding="utf-8")

    def run(self, job: FFmpegJob, on_progress: Callable[[float], None] | None = None) -> bool:
        """Make the job's output. Returns True when it came from the render cache."""
        self.write(job.files)

        def make() -> None:
            self.runner([*job.args, job.output], cwd=self.work, expected_duration=job.duration,
                        on_progress=on_progress, cancel=self.cancel)

        if job.cached and self.cache is not None:
            return self.cache.run(job.args, self.work / job.output, job.script, make)
        make()
        return False

    def expect_frames(self, args: Sequence[str], want: int, what: str) -> None:
        """Stop with a clear error if FFmpeg wrote fewer frames than planned (it can end early without failing)."""
        got = count_frames(list(args), cwd=self.work)
        if got < want:
            raise FFmpegError(f"Rendering {what} came out short: {got} of {want} frames "
                              f"({(want - got) / max(1, want) * 100:.0f}% missing). See the FFmpeg warnings in the log.")

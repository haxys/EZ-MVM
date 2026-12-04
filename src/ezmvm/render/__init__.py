"""Rendering: the timeline planned as FFmpeg jobs, and an executor that runs them.

    renderer.py  Renderer: analyse -> timeline -> shot jobs -> join jobs -> final jobs (sound, picture, mux)
    jobs.py      FFmpegJob (a planned run) and Executor (writes work files, render cache, runs FFmpeg)
    audio.py     the soundtrack graph: song window, clip sound, ducking; preview_mix
    filters.py   shared filter snippets and the output Format
"""

from ..song import ANALYSIS_SR, audio_window, detect_beats
from .audio import DUCK_RAMP, MIN_FADE, ClipSound, audio_graph, clip_sounds, duck_expr, duck_intervals, preview_mix
from .filters import AUDIO_FMT, Format, fit_filter, scale_filter
from .jobs import Executor, FFmpegJob
from .renderer import Progress, ProgressFn, Renderer, render, render_animatic

__all__ = [
    "ANALYSIS_SR", "AUDIO_FMT", "ClipSound", "DUCK_RAMP", "Executor", "FFmpegJob", "Format", "MIN_FADE", "Progress",
    "ProgressFn", "Renderer", "audio_graph", "audio_window", "clip_sounds", "detect_beats", "duck_expr",
    "duck_intervals", "fit_filter", "preview_mix", "render", "render_animatic", "scale_filter",
]

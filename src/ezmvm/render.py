"""The render pipeline: analyse -> plan -> normalise shots -> one final FFmpeg pass.

Stages report progress through a single callback so the CLI and the GUI share this code unchanged.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .config import Project
from .media import Cancelled, decode_audio, default_font, filter_script_args, probe, run_ffmpeg
from .plugins import BeatDetector, OverlayContext, Registry, default_registry
from .timeline import EditPlan, build_plan

log = logging.getLogger(__name__)

ANALYSIS_SR = 22050
AUDIO_FMT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


@dataclass
class Progress:
    stage: str
    fraction: float  # overall 0..1


ProgressFn = Callable[[Progress], None]


def audio_window(project: Project) -> tuple[Path, float, float]:
    path = project.resolve(project.audio.path)
    info = probe(path)
    if not info.has_audio or not info.duration:
        raise ValueError(f"{project.audio.path} has no readable audio")
    start = max(0.0, project.audio.start)
    end = min(project.audio.end or info.duration, info.duration)
    if end - start <= 1.0:
        raise ValueError("The audio window is shorter than one second")
    return path, start, end - start


def detect_beats(project: Project, registry: Registry | None = None) -> tuple[np.ndarray, float]:
    """Beat times relative to the audio window's start, and the window's duration."""
    registry = registry or default_registry()
    path, start, duration = audio_window(project)
    samples = decode_audio(path, ANALYSIS_SR, start, duration)
    detector = registry.create("beat_detectors", project.beats.detector, **project.beats.options)
    assert isinstance(detector, BeatDetector)
    beats = np.asarray(detector.detect(samples, ANALYSIS_SR), dtype=float)
    return np.sort(beats[(beats >= 0) & (beats <= duration)]), duration


def scale_filter(w: int, h: int, fps: int, fit: str) -> str:
    if fit == "pad":
        geo = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    elif fit == "crop":
        geo = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    else:
        raise ValueError("output.fit must be 'crop' or 'pad'")
    return f"{geo},setsar=1,fps={fps},format=yuv420p"


class Renderer:
    def __init__(self, project: Project, registry: Registry | None = None,
                 on_progress: ProgressFn | None = None, cancel: threading.Event | None = None,
                 workers: int | None = None, keep_temp: bool = False) -> None:
        self.p = project
        self.reg = registry or default_registry()
        self.on_progress = on_progress or (lambda _p: None)
        self.cancel = cancel or threading.Event()
        self.workers = workers or max(1, min(4, (os.cpu_count() or 2) // 2))
        self.keep_temp = keep_temp

    # Overall progress budget per stage.
    _STAGES = {"analyse": (0.0, 0.05), "shots": (0.05, 0.55), "final": (0.55, 1.0)}

    def _report(self, stage: str, frac: float) -> None:
        lo, hi = self._STAGES[stage]
        self.on_progress(Progress(stage, lo + (hi - lo) * max(0.0, min(1.0, frac))))

    def _check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    # ------------------------------------------------------------------ public
    def render(self) -> Path:
        problems = self.p.validate()
        if problems:
            raise ValueError("Project is not ready:\n  - " + "\n  - ".join(problems))
        out_path = self.p.resolve(self.p.output.path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        self._report("analyse", 0)
        beats, duration = detect_beats(self.p, self.reg)
        plan = build_plan(self.p, beats, duration, self.reg)
        bpm = f"{plan.bpm:.1f}" if plan.bpm else "?"
        log.info("Detected %d beats (~%s BPM); %d shots", len(beats), bpm, len(plan.segments))
        self._report("analyse", 1)
        self._check()

        work = Path(tempfile.mkdtemp(prefix="ezmvm-"))
        try:
            shot_files = self._render_shots(plan, work)
            self._render_final(plan, shot_files, work, out_path)
        finally:
            if self.keep_temp:
                log.info("Kept temporary files in %s", work)
            else:
                shutil.rmtree(work, ignore_errors=True)
        log.info("Wrote %s", out_path)
        return out_path

    # ------------------------------------------------------------------ stage 1
    def _render_shots(self, plan: EditPlan, work: Path) -> list[Path]:
        """Cut every shot to exact length at the output size/fps, so the final pass is uniform."""
        o = self.p.output
        vf = scale_filter(o.width, o.height, o.fps, o.fit)
        total = len(plan.segments)
        done = [0.0] * total
        lock = threading.Lock()

        def one(i: int) -> Path:
            self._check()
            seg = plan.segments[i]
            length = seg.shot.length
            dst = work / f"shot_{i:04d}.mp4"
            # Freeze the last frame if the source is too short, then trim to the exact length.
            filt = f"{vf},tpad=stop_mode=clone:stop_duration={length:.3f},trim=duration={length:.3f},setpts=PTS-STARTPTS"

            def prog(f: float) -> None:
                with lock:
                    done[i] = f
                    self._report("shots", sum(done) / total)

            run_ffmpeg(["-ss", f"{seg.shot.start:.3f}", "-t", f"{length + 0.5:.3f}", "-i", str(seg.shot.path),
                        "-an", "-vf", filt, "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                        "-g", str(o.fps), str(dst)],
                       expected_duration=length, on_progress=prog, cancel=self.cancel)
            return dst

        with ThreadPoolExecutor(self.workers) as pool:
            return list(pool.map(one, range(total)))

    # ------------------------------------------------------------------ stage 2
    def _render_final(self, plan: EditPlan, shots: list[Path], work: Path, out_path: Path) -> None:
        o, p = self.p.output, self.p
        inputs: list[list[str]] = [["-i", s.name] for s in shots]  # cwd=work keeps names short
        graph: list[str] = []

        for i in range(len(shots)):
            graph.append(f"[{i}:v]settb=AVTB,setpts=PTS-STARTPTS[s{i}]")
        cur = "s0"
        for k, seg in enumerate(plan.segments[:-1]):
            trans = self.reg.create("transitions", seg.transition)
            nxt = f"x{k}"
            graph.append(trans.filter(cur, f"s{k + 1}", nxt, seg.end, seg.transition_duration))
            cur = nxt

        # Song.
        audio_path, a_start, a_dur = audio_window(p)
        a_idx = len(inputs)
        inputs.append(["-ss", f"{a_start:.3f}", "-t", f"{a_dur:.3f}", "-i", str(audio_path)])
        fade = min(p.audio.fade_out, a_dur / 2)
        afade = f",afade=t=out:st={a_dur - fade:.3f}:d={fade:.3f}" if fade > 0 else ""
        graph.append(f"[{a_idx}:a]{AUDIO_FMT},atrim=duration={a_dur:.3f},asetpts=PTS-STARTPTS{afade}[amain]")

        # Overlays (main section only, so the intro and credits stay clean).
        ctx = OverlayContext(o.width, o.height, o.fps, plan.duration, p.base_dir, inputs, _input_offset=0)
        for j, spec in enumerate(p.overlays):
            ov = self.reg.create("overlays", spec.type, **spec.options)
            nxt = f"ov{j}"
            graph.append(ov.filter(ctx, cur, nxt))
            cur = nxt
        graph.append(f"[{cur}]format=yuv420p,setsar=1[vmain]")

        parts = [("vmain", "amain")]
        total = plan.duration

        if p.intro:
            iv, ia, dur = self._intro(inputs, graph)
            parts.insert(0, (iv, ia))
            total += dur
        if p.credits:
            cv, ca = self._credits(inputs, graph, work)
            parts.append((cv, ca))
            total += p.credits.duration

        if len(parts) > 1:
            streams = "".join(f"[{v}][{a}]" for v, a in parts)
            graph.append(f"{streams}concat=n={len(parts)}:v=1:a=1[vout][aout]")
            vout, aout = "vout", "aout"
        else:
            vout, aout = "vmain", "amain"

        script = work / "graph.txt"
        script.write_text(";\n".join(graph), encoding="utf-8")
        args = [a for inp in inputs for a in inp]
        args += [*filter_script_args(script.name), "-map", f"[{vout}]", "-map", f"[{aout}]",
                 "-c:v", "libx264", "-preset", o.preset, "-crf", str(o.crf), "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(out_path)]
        run_ffmpeg(args, cwd=work, expected_duration=total,
                   on_progress=lambda f: self._report("final", f), cancel=self.cancel)

    def _intro(self, inputs: list[list[str]], graph: list[str]) -> tuple[str, str, float]:
        o = self.p.output
        path = self.p.resolve(self.p.intro.path)
        info = probe(path)
        idx = len(inputs)
        inputs.append(["-i", str(path)])
        dur = info.duration or 0.0
        graph.append(f"[{idx}:v]{scale_filter(o.width, o.height, o.fps, o.fit)},settb=AVTB,setpts=PTS-STARTPTS[iv]")
        if info.has_audio:
            graph.append(f"[{idx}:a]{AUDIO_FMT},apad,atrim=duration={dur:.3f},asetpts=PTS-STARTPTS[ia]")
        else:
            graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},aformat=sample_fmts=fltp[ia]")
        return "iv", "ia", dur

    def _credits(self, inputs: list[list[str]], graph: list[str], work: Path) -> tuple[str, str]:
        o, c = self.p.output, self.p.credits
        font = self.p.resolve(c.font) if c.font else default_font()
        if font is None or not Path(font).exists():
            raise ValueError("No font found for the credits. Set credits.font to a .ttf file.")
        # Copy the font and write each line to a file in the work dir, so nothing in the
        # filtergraph needs escaping (Windows drive letters and quotes break drawtext options).
        shutil.copyfile(font, work / ("font" + Path(font).suffix))
        fontname = "font" + Path(font).suffix
        lines = c.lines or [""]
        spacing = int(c.fontsize * 1.5)
        top = f"(h-{spacing * len(lines)})/2"
        fade = min(0.75, c.duration / 4)
        draws = []
        for i, line in enumerate(lines):
            (work / f"credit_{i}.txt").write_text(line, encoding="utf-8")
            draws.append(f"drawtext=fontfile={fontname}:textfile=credit_{i}.txt:expansion=none:"
                         f"fontsize={c.fontsize}:fontcolor={c.color}:x=(w-text_w)/2:y={top}+{i * spacing}")
        graph.append(f"color=c={c.background}:s={o.width}x{o.height}:r={o.fps}:d={c.duration:.3f},"
                     f"{','.join(draws)},fade=t=in:d={fade:.3f},fade=t=out:st={c.duration - fade:.3f}:d={fade:.3f},"
                     f"format=yuv420p,setsar=1,settb=AVTB[cv]")
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={c.duration:.3f},aformat=sample_fmts=fltp[ca]")
        return "cv", "ca"


def render(project: Project, **kwargs) -> Path:
    return Renderer(project, **kwargs).render()

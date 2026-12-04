"""The render pipeline: analyse -> timeline -> compose each shot -> join shots in segments -> final pass.

The same pipeline renders the animatic: a fast, low-resolution preview in which slots without
footage are labelled color fields, with section names, beat ticks and transition names burned in.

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
from typing import Callable, Sequence

import numpy as np

from .choreography import Project, credits_background_image
from .credits import CreditsPlan, plan_credits
from . import render_cache
from .render_cache import RenderCache
from .media import Cancelled, FFmpegError, count_frames, decode_audio, default_font, filter_script_args, probe, run_ffmpeg
from .framing import Placement, changed_regions, timeline_placements
from .effects import audio_segments, frame_filter, make as make_effect, setpts_expr, shot_context
from .plugins import BeatDetector, Layout, OverlayContext, Registry, TimeMap, TransitionContext, default_registry
from .timeline import Timeline, TimelineShot, build_timeline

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


def fit_filter(w: int, h: int, fit: str) -> str:
    if fit == "pad":
        return f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    if fit == "crop":
        return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
    raise ValueError("output.fit must be 'crop' or 'pad'")


def scale_filter(w: int, h: int, fps: int, fit: str) -> str:
    if fit == "pad":
        geo = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    elif fit == "crop":
        geo = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    else:
        raise ValueError("output.fit must be 'crop' or 'pad'")
    return f"{geo},setsar=1,fps={fps},format=yuv420p"


@dataclass
class Format:
    width: int
    height: int
    fps: int
    fit: str
    crf: int
    preset: str


def _enable_any(times: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in times)


# ----------------------------------------------------------------------------- audio
MIN_FADE = 0.015   # every clip sound fades in and out at least this much, so hard cuts don't click
DUCK_RAMP = 0.25   # seconds the music takes to dip under (and come back from) a clip's sound


@dataclass
class ClipSound:
    """One slot's own sound, placed on the output timeline."""

    path: Path
    at: float          # output time at which the shot (and its sound) starts
    start: float       # in-point in the clip
    length: float      # output seconds, including the outgoing transition
    rate: float        # beat-sync speed; the sound is time-stretched to match (pitch unchanged)
    volume: float
    fade_in: float     # matches the incoming transition
    fade_out: float    # matches the outgoing transition
    time_map: TimeMap | None = None  # speed ramp: the sound follows it (pitch kept)


def clip_sounds(tl: Timeline) -> list[ClipSound]:
    """Every slot that plays its clip's sound. Clips without an audio stream are skipped."""
    out: list[ClipSound] = []
    playing: dict[int, int] = {}  # slot index in the previous shot -> its sound in `out`
    for k, shot in enumerate(tl.shots):
        length = shot.length
        prev = tl.shots[k - 1].transition_duration if k else 0.0
        now: dict[int, int] = {}
        for j, slot in enumerate(shot.slots):
            if not slot.audio or slot.clip is None or slot.volume <= 0:
                continue
            if not probe(slot.clip).has_audio:
                log.warning("%s has no sound; ignoring 'play clip sound' for shot %d", slot.clip.name, k + 1)
                continue
            fade_out = min(max(shot.transition_duration, MIN_FADE), length / 2)
            n = playing.get(slot.follows) if slot.follows is not None else None
            if n is not None and abs(out[n].volume - slot.volume) < 1e-6:
                # A followed slot keeps playing the same sound: extend it instead of crossfading it with itself.
                s = out[n]
                out[n] = ClipSound(s.path, s.at, s.start, shot.start - s.at + length, s.rate, s.volume,
                                   s.fade_in, fade_out, s.time_map)  # a time map runs on at its last speed
                now[j] = n
                continue
            now[j] = len(out)
            out.append(ClipSound(slot.clip, shot.start, slot.start, length, slot.rate or 1.0, slot.volume,
                                 min(max(prev, MIN_FADE), length / 2), fade_out, slot.time_map))
        playing = now
    return out


def duck_intervals(sounds: list[ClipSound], ramp: float = DUCK_RAMP) -> list[tuple[float, float]]:
    """Output-time spans with clip sound, merged where the music wouldn't have time to come back up."""
    spans = sorted((s.at, s.at + s.length) for s in sounds)
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a - merged[-1][1] < 2 * ramp:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def duck_expr(spans: list[tuple[float, float]], level: float, ramp: float = DUCK_RAMP) -> str:
    """A `volume` expression that dips the music to `level` over each span, ramping in and out."""
    r = f"{ramp:.3f}"
    terms = [f"clip(min((t-{a - ramp:.3f})/{r},({b + ramp:.3f}-t)/{r}),0,1)" for a, b in spans]
    return f"1-{1 - level:.4f}*min(1,{'+'.join(terms)})"


def audio_graph(p: Project, tl: Timeline, inputs: list[list[str]], graph: list[str], out: str) -> None:
    """Append the song (and any clip sound mixed over it) to an FFmpeg graph, ending in [out]."""
    audio_path, a_start, a_dur = audio_window(p)
    a_idx = len(inputs)
    inputs.append(["-ss", f"{a_start:.3f}", "-t", f"{a_dur:.3f}", "-i", str(audio_path)])
    fade = min(p.audio.fade_out, a_dur / 2)
    afade = f",afade=t=out:st={a_dur - fade:.3f}:d={fade:.3f}" if fade > 0 else ""
    sounds = clip_sounds(tl)
    music = out if not sounds else f"{out}_music"
    duck = ""
    if sounds and p.audio.duck < 1:
        duck = f",volume='{duck_expr(duck_intervals(sounds), p.audio.duck)}':eval=frame"
    graph.append(f"[{a_idx}:a]{AUDIO_FMT},atrim=duration={a_dur:.3f},asetpts=PTS-STARTPTS{afade}{duck}[{music}]")
    if not sounds:
        return
    labels = []
    for n, s in enumerate(sounds):
        idx = len(inputs)
        label = f"{out}_c{n}"
        if s.time_map is not None:
            # Speed ramp: each part of the sound is stretched like the footage, so an impact lands on the beat.
            inputs.append(["-ss", f"{s.time_map.start:.3f}", "-t", f"{s.time_map.span(s.length) + 0.1:.3f}",
                           "-i", str(s.path)])
            graph.append(audio_segments(s.time_map, s.length, f"{idx}:a", f"{label}_r", AUDIO_FMT))
            head = f"[{label}_r]"
        else:
            inputs.append(["-ss", f"{s.start:.3f}", "-t", f"{s.rate * s.length + 0.1:.3f}", "-i", str(s.path)])
            # atempo keeps pitch while matching the footage's beat-sync speed (at most a few percent).
            tempo = f",atempo={s.rate:.5f}" if abs(s.rate - 1.0) > 1e-4 else ""
            head = f"[{idx}:a]{AUDIO_FMT},asetpts=PTS-STARTPTS{tempo},"
        graph.append(
            f"{head}apad,atrim=duration={s.length:.3f},"
            f"afade=t=in:d={s.fade_in:.3f}:curve=qsin,"
            f"afade=t=out:st={s.length - s.fade_out:.3f}:d={s.fade_out:.3f}:curve=qsin,"
            f"volume={s.volume:.3f},adelay=delays={round(s.at * 1000)}:all=1[{label}]")
        labels.append(label)
    streams = "".join(f"[{x}]" for x in [music, *labels])
    graph.append(f"{streams}amix=inputs={len(labels) + 1}:duration=first:dropout_transition=0:normalize=0[{out}]")


def preview_mix(project: Project, tl: Timeline, out_path: Path, cancel: threading.Event | None = None) -> Path:
    """Render only the soundtrack (song + clip sound) to a WAV file, for the editor's playback."""
    inputs: list[list[str]] = []
    graph: list[str] = []
    audio_graph(project, tl, inputs, graph, "mix")
    out_path = Path(out_path)
    script = out_path.with_suffix(".graph.txt")
    script.write_text(";\n".join(graph), encoding="utf-8")
    args = [a for inp in inputs for a in inp]
    args += [*filter_script_args(script.name), "-map", "[mix]", "-c:a", "pcm_s16le", out_path.name]
    run_ffmpeg(args, cwd=out_path.parent, expected_duration=tl.duration, cancel=cancel)
    return out_path


class Renderer:
    def __init__(self, project: Project, registry: Registry | None = None,
                 on_progress: ProgressFn | None = None, cancel: threading.Event | None = None,
                 workers: int | None = None, keep_temp: bool = False, animatic: bool = False,
                 use_cache: bool = True) -> None:
        self.p = project
        self.reg = registry or default_registry()
        self.on_progress = on_progress or (lambda _p: None)
        self.cancel = cancel or threading.Event()
        self.workers = workers or max(1, min(4, (os.cpu_count() or 2) // 2))
        self.keep_temp = keep_temp
        self.animatic = animatic
        o, a = project.output, project.animatic
        if animatic:
            self.fmt = Format(a.width, a.height, a.fps, o.fit, 26, "ultrafast")
        else:
            self.fmt = Format(o.width, o.height, o.fps, o.fit, o.crf, o.preset)
        self.font: str | None = None  # font file name inside the work dir
        self.use_cache = use_cache
        self.cache: RenderCache | None = None

    def plan_placements(self, tl: Timeline) -> list[list[Placement | None]]:
        """Where each slot's clip sits on screen; continued clips keep their place (see framing.py)."""
        def size_of(path: Path) -> tuple[int, int] | None:
            try:
                return probe(path).display_size
            except Exception:  # unreadable: let FFmpeg fit it per panel (and report the real error)
                return None
        return timeline_placements(tl, self.reg, self.fmt.width, self.fmt.height, self.fmt.fit, size_of)

    # Overall progress budget per stage.
    _STAGES = {"analyse": (0.0, 0.05), "shots": (0.05, 0.5), "join": (0.5, 0.75), "final": (0.75, 1.0)}

    # Shots joined per FFmpeg run. Every input is a decoder with its own frame buffers and file handle, so
    # one graph over a whole song's shots grows with the edit (gigabytes at 1080p, and past macOS's default
    # limit of 256 open files). Joining a few at a time keeps memory and handles bounded.
    SEGMENT_SHOTS = 12

    def _report(self, stage: str, frac: float) -> None:
        lo, hi = self._STAGES[stage]
        self.on_progress(Progress(stage, lo + (hi - lo) * max(0.0, min(1.0, frac))))

    def _check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def output_path(self) -> Path:
        if not self.animatic:
            return self.p.resolve(self.p.output.path)
        if self.p.animatic.path:
            return self.p.resolve(self.p.animatic.path)
        main = self.p.resolve(self.p.output.path)
        return main.with_name(f"{main.stem}_animatic.mp4")

    def timeline(self) -> Timeline:
        beats, duration = detect_beats(self.p, self.reg)
        footage = not self.animatic or self.p.animatic.use_clips
        return build_timeline(self.p, beats, duration, self.reg, footage=footage)

    # ------------------------------------------------------------------ public
    def render(self) -> Path:
        problems = self.p.validate(animatic=self.animatic)
        if problems:
            raise ValueError("Project is not ready:\n  - " + "\n  - ".join(problems))
        out_path = self.output_path()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        self._report("analyse", 0)
        tl = self.timeline()
        bpms = ", ".join(f"{s.name} {s.bpm:.0f}" for s in tl.sections if s.bpm) or "no beat"
        log.info("%d sections (BPM: %s), %d shots", len(tl.sections), bpms, len(tl.shots))
        slow = sum(1 for sh in tl.shots if any(sl.time_map and sl.time_map.smooth == "motion" for sl in sh.slots))
        if slow and not self.animatic:
            log.warning("%d shot(s) use motion-smoothed slow motion: expect this render to take noticeably longer",
                        slow)
        self._report("analyse", 1)
        self._check()

        work = Path(tempfile.mkdtemp(prefix="ezmvm-"))
        self.cache = RenderCache(work, enabled=self.use_cache)
        try:
            font = self._font_path()
            if font:
                self.font = "font" + font.suffix.lower()
                shutil.copyfile(font, work / self.font)
            places = self.plan_placements(tl)
            shot_files = self._render_shots(tl, work, places)
            main = self._join_shots(tl, shot_files, work, places)
            self._render_final(tl, main, work, out_path)
            c = self.cache
            if c.hits:
                log.info("Reused %d of %d rendered pieces from the render cache", c.hits, c.hits + c.misses)
            render_cache.prune()
        finally:
            if self.keep_temp:
                log.info("Kept temporary files in %s", work)
            else:
                shutil.rmtree(work, ignore_errors=True)
        log.info("Wrote %s", out_path)
        return out_path

    def _font_path(self) -> Path | None:
        c = self.p.credits
        if c and c.font:
            return self.p.resolve(c.font)
        return default_font()

    def _text(self, work: Path, name: str, text: str, size: int, x: str, y: str, color: str = "white",
              box: bool = False, enable: str | None = None) -> str:
        """A drawtext filter reading its text from a file in the work dir (no escaping needed)."""
        if not self.font:
            return "null"
        (work / name).write_text(text, encoding="utf-8")
        f = (f"drawtext=fontfile={self.font}:textfile={name}:expansion=none:fontsize={size}:"
             f"fontcolor={color}:x={x}:y={y}")
        if box:
            f += f":box=1:boxcolor=black@0.55:boxborderw={max(2, size // 4)}"
        if enable:
            f += f":enable='{enable}'"
        return f

    # ------------------------------------------------------------------ stage 1: compose shots
    def _render_shots(self, tl: Timeline, work: Path, places: list[list[Placement | None]]) -> list[Path]:
        total = len(tl.shots)
        done = [0.0] * total
        lock = threading.Lock()

        def one(i: int) -> Path:
            self._check()

            def prog(f: float) -> None:
                with lock:
                    done[i] = f
                    self._report("shots", sum(done) / total)

            ctx = shot_context(self.p, tl, i, self.fmt.width, self.fmt.height, self.fmt.fps, self.animatic)
            return self._compose_shot(i, tl.shots[i], work, prog, ctx, places[i])

        with ThreadPoolExecutor(self.workers) as pool:
            return list(pool.map(one, range(total)))

    def _compose_shot(self, i: int, shot: TimelineShot, work: Path, prog, ctx=None,
                      placements: Sequence[Placement | None] = ()) -> Path:
        """Render one shot at exact length: every layout panel filled with footage or a placeholder."""
        f = self.fmt
        length = shot.length
        layout = self.reg.create("layouts", shot.layout)
        assert isinstance(layout, Layout)
        panels = layout.panels(f.width, f.height)
        inputs: list[str] = []
        graph = [f"color=c=black:s={f.width}x{f.height}:r={f.fps}:d={length:.3f}[base]"]
        labels: list[tuple[str, int, int]] = []  # (stream label, x, y)
        layer = {id(pn): i for i, pn in enumerate(panels)}  # later panels are drawn on top
        order: list[int] = []
        n_inputs = 0

        for j, slot in enumerate(shot.slots):
            mine = [p for p in panels if p.slot == j]
            if not mine:
                continue
            if slot.clip is not None:
                place = placements[j] if j < len(placements) else None
                tm = slot.time_map
                if tm is not None:
                    # Speed ramp: fast, then slow from the landing beat. Smoothing slow motion is costly, so
                    # it runs after scaling down to the largest panel this footage fills.
                    inputs += ["-ss", f"{tm.start:.3f}", "-t", f"{tm.span(length) + 0.5:.3f}", "-i", str(slot.clip)]
                    big = max(mine, key=lambda pn: pn.w * pn.h)
                    smooth = tm.smooth != "none" and not self.animatic  # previews stay fast
                    pre = ((f"scale={place.w}:{place.h},setsar=1," if place else f"{fit_filter(big.w, big.h, f.fit)},")
                           if smooth else "")
                    speed = f"setpts='{setpts_expr(tm)}',{pre}"
                    rate_filter = frame_filter(tm, f.fps) if smooth else f"fps={f.fps}"
                else:
                    rate = slot.rate or 1.0
                    inputs += ["-ss", f"{slot.start:.3f}", "-t", f"{rate * length + 0.5:.3f}", "-i", str(slot.clip)]
                    # Beat sync may speed footage up or slow it down a little (rate 1.05 = 5% faster).
                    speed = f"setpts=(PTS-STARTPTS)/{rate:.5f}," if abs(rate - 1.0) > 1e-4 else ""
                    rate_filter = f"fps={f.fps}"
                src = (f"[{n_inputs}:v]{speed}{rate_filter},tpad=stop_mode=clone:stop_duration={length:.3f},"
                       f"trim=duration={length:.3f},setpts=PTS-STARTPTS")
                n_inputs += 1
                names = [f"c{j}_{k}" for k in range(len(mine))]
                graph.append(f"{src},split={len(mine)}" + "".join(f"[{n}]" for n in names) if len(mine) > 1
                             else f"{src}[{names[0]}]")
                for k, (pnl, nm) in enumerate(zip(mine, names)):
                    flip = ",hflip" if pnl.hflip else ""
                    if place is not None:  # one panel: a window into the clip where it sits on screen
                        cx, cy = place.crop(pnl)
                        scale = "" if tm is not None and smooth else f"scale={place.w}:{place.h},setsar=1,"
                        geo = f"{scale}crop={pnl.w}:{pnl.h}:{cx}:{cy}"
                    else:
                        geo = fit_filter(pnl.w, pnl.h, f.fit)
                    graph.append(f"[{nm}]{geo}{flip}[p{j}_{k}]")
                    labels.append((f"p{j}_{k}", pnl.x, pnl.y))
                    order.append(layer[id(pnl)])
            else:
                for k, pnl in enumerate(mine):
                    text = slot.label
                    size = int(max(10, min(pnl.h / 9, pnl.w * 0.92 / (0.58 * max(len(text), 6)))))
                    border = max(2, min(pnl.w, pnl.h) // 90)
                    draw = self._text(work, f"label_{i}_{j}_{k}.txt", text, size, "(w-text_w)/2", "(h-text_h)/2")
                    if pnl.hflip:
                        draw += "," + self._text(work, f"mirror_{i}_{j}_{k}.txt", "mirrored", max(9, size * 2 // 3),
                                                 "(w-text_w)/2", f"(h+text_h)/2+{size}")
                    graph.append(f"color=c={slot.color}:s={pnl.w}x{pnl.h}:r={f.fps}:d={length:.3f},"
                                 f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.35:t={border},{draw}[p{j}_{k}]")
                    labels.append((f"p{j}_{k}", pnl.x, pnl.y))
                    order.append(layer[id(pnl)])

        cur = "base"
        labels = [lbl for _, lbl in sorted(zip(order, labels), key=lambda t: t[0])]
        for n, (lbl, x, y) in enumerate(labels):
            graph.append(f"[{cur}][{lbl}]overlay=x={x}:y={y}:eof_action=pass[o{n}]")
            cur = f"o{n}"
        if ctx is not None:
            for n, spec in enumerate(shot.effects):
                frag = make_effect(spec, self.reg).filter(ctx, cur, f"fx{n}")
                if frag:
                    graph.append(frag)
                    cur = f"fx{n}"
        graph.append(f"[{cur}]trim=duration={length:.3f},setpts=PTS-STARTPTS,format=yuv420p[v]")

        script = work / f"shot_{i:04d}.txt"
        script.write_text(";\n".join(graph), encoding="utf-8")
        dst = work / f"shot_{i:04d}.mp4"
        crf = "16" if not self.animatic else str(self.fmt.crf)
        args = [*inputs, *filter_script_args(script.name), "-map", "[v]", "-an",
                "-c:v", "libx264", "-preset", "veryfast" if not self.animatic else "ultrafast",
                "-crf", crf, "-g", str(f.fps)]
        make = lambda: run_ffmpeg([*args, dst.name], cwd=work, expected_duration=length, on_progress=prog,
                                  cancel=self.cancel)
        if self.cache is None:
            make()
        elif self.cache.run(args, dst, script.name, make):
            prog(1.0)
        return dst

    # ------------------------------------------------------------------ stage 2: join shots
    def _transition(self, tl: Timeline, k: int, left: str, right: str, out: str, origin: float,
                    places: list[list[Placement | None]]) -> str:
        """The filter for the transition out of shot k, with times relative to `origin`."""
        f = self.fmt
        shot = tl.shots[k]
        trans = self.reg.create("transitions", shot.transition)
        kw = {}
        if getattr(trans, "layout_aware", False):
            after = tl.shots[k + 1]
            to_panels = tuple(self.reg.create("layouts", after.layout).panels(f.width, f.height))
            from_panels = tuple(self.reg.create("layouts", shot.layout).panels(f.width, f.height))
            # A continued clip keeps its pixels, so only the rest of the frame changes.
            changed = changed_regions(f.width, f.height, from_panels, to_panels, places[k], places[k + 1],
                                      [sl.follows for sl in after.slots], after.layout == shot.layout)
            kw["ctx"] = TransitionContext(
                f.width, f.height, f.fps, shot.layout, after.layout, from_panels, to_panels, changed)
        return trans.filter(left, right, out, shot.end - origin, shot.transition_duration, **kw)

    def segments(self, tl: Timeline, keys: Sequence[str] | None = None) -> list[tuple[int, int]]:
        """Shot ranges [a, b) joined per FFmpeg run.

        Without `keys`: SEGMENT_SHOTS shots each. With the shots' cache keys: a segment ends after a shot
        whose key picks it (about one in SEGMENT_SHOTS), so boundaries follow the content rather than the
        count. Adding or removing a shot then only changes the segment around it, and every other segment
        is found in the render cache. Segments stay between a quarter of and twice SEGMENT_SHOTS shots.
        """
        n, size = len(tl.shots), max(1, self.SEGMENT_SHOTS)
        if keys is None or size == 1:
            return [(a, min(a + size, n)) for a in range(0, n, size)]
        lo, hi = max(1, size // 4), size * 2
        out, a = [], 0
        for k in range(n):
            length = k + 1 - a
            if length >= hi or (length >= lo and int(keys[k][:8], 16) % size == 0):
                out.append((a, k + 1))
                a = k + 1
        if a < n:
            out.append((a, n))
        return out

    def _join_shots(self, tl: Timeline, shots: list[Path], work: Path,
                    places: list[list[Placement | None]]) -> Path:
        """Join the shot files with their transitions into one video, a few shots per FFmpeg run.

        Segment [a, b) covers output time [start of shot a, start of shot b). A transition into shot a
        starts at that boundary, so the segment also reads shot a-1 to build it, then trims it away.
        Segments are cut on the output's frame grid, so they add up to the exact length.
        """
        f = self.fmt
        keys = [self.cache.keys.get(p.name) for p in shots] if self.cache is not None else None
        segs = self.segments(tl, keys if keys and all(keys) else None)
        frame = lambda t: round(t * f.fps)
        bounds = [tl.shots[a].start for a, _ in segs] + [tl.duration]
        weights = [sum(tl.shots[k].length for k in range(a, b)) for a, b in segs]
        done = [0.0] * len(segs)
        files = []
        for j, (a, b) in enumerate(segs):
            self._check()
            first = a - 1 if a > 0 and tl.shots[a - 1].transition_duration > 0 else a
            origin = tl.shots[first].start
            inputs = [arg for k in range(first, b) for arg in ("-i", shots[k].name)]
            graph = [f"[{k - first}:v]settb=AVTB,setpts=PTS-STARTPTS[s{k}]" for k in range(first, b)]
            cur = f"s{first}"
            for k in range(first, b - 1):
                graph.append(self._transition(tl, k, cur, f"s{k + 1}", f"x{k}", origin, places))
                cur = f"x{k}"
            skip = frame(bounds[j]) - frame(origin)
            count = frame(bounds[j + 1]) - frame(bounds[j])
            # Clone the last frame if rounding leaves the chain a frame short; trim to the exact frame count.
            graph.append(f"[{cur}]tpad=stop_mode=clone:stop_duration=1,trim=start_frame={skip}:end_frame={skip + count},"
                         f"setpts=N/({f.fps}*TB),format=yuv420p[v]")
            script = work / f"join_{j:04d}.txt"
            script.write_text(";\n".join(graph), encoding="utf-8")
            dst = work / f"join_{j:04d}.mp4"
            files.append(dst)

            def prog(fr: float, j: int = j) -> None:
                done[j] = fr
                self._report("join", sum(w * d for w, d in zip(weights, done)) / (sum(weights) or 1))

            args = [*inputs, *filter_script_args(script.name), "-map", "[v]", "-an", "-r", str(f.fps),
                    "-c:v", "libx264", "-preset", "veryfast" if not self.animatic else "ultrafast",
                    "-crf", "16" if not self.animatic else str(f.crf), "-g", str(f.fps)]
            make = lambda args=args, dst=dst, count=count, prog=prog: run_ffmpeg(
                [*args, dst.name], cwd=work, expected_duration=count / f.fps, on_progress=prog, cancel=self.cancel)
            if self.cache is None:
                make()
            elif self.cache.run(args, dst, script.name, make):
                prog(1.0)
            self._expect_frames(["-i", dst.name], work, count, f"joined shots {a + 1}-{b}")
        if len(files) == 1:
            return files[0]
        listing = work / "joined.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in files), encoding="utf-8")
        self._expect_frames(["-f", "concat", "-safe", "0", "-i", listing.name], work,
                            frame(tl.duration), "the joined picture")
        return listing

    @staticmethod
    def _expect_frames(args: list[str], work: Path, want: int, what: str) -> None:
        """Stop with a clear error if FFmpeg wrote fewer frames than planned (it can end early without failing)."""
        got = count_frames(args, cwd=work)
        if got < want:
            raise FFmpegError(f"Rendering {what} came out short: {got} of {want} frames "
                              f"({(want - got) / max(1, want) * 100:.0f}% missing). See the FFmpeg warnings in the log.")

    # ------------------------------------------------------------------ stage 3: assemble
    def _render_final(self, tl: Timeline, main: Path, work: Path, out_path: Path) -> None:
        """Soundtrack, overlays, animatic guides, intro and credits over the joined video.

        Picture and sound are rendered in separate FFmpeg runs and then muxed. In one graph, FFmpeg 9.0 (the
        build bundled on macOS) stalled the sound's timestamps where the joined picture crossed a segment
        boundary: the soundtrack stopped there while the picture ran on, and players stuttered.
        """
        f, p = self.fmt, self.p
        # -reinit_filter 0: segments made from differently tagged clips (colour space, range) change the frame
        # properties at a seam. FFmpeg would rebuild the filters there, restarting setpts' frame count N, so every
        # frame after the seam was stamped over earlier ones and dropped: the picture came out short or froze.
        if main.suffix == ".txt":  # several joined segments: read them back to back as one stream
            vin: list[list[str]] = [["-reinit_filter", "0", "-f", "concat", "-safe", "0", "-i", main.name]]
        else:
            vin = [["-reinit_filter", "0", "-i", main.name]]  # cwd=work keeps names short
        # Timestamps come from the frame count, not the concat demuxer: the joined picture is exactly one frame
        # per 1/fps, and on macOS FFmpeg 9.0 sometimes stamped every segment after a seam with the seam's time,
        # so the picture jumped to its last frame there while the guides and sound ran on.
        vgraph: list[str] = [f"[0:v]settb=AVTB,setpts=N/({f.fps}*TB)[main]"]
        ain: list[list[str]] = []
        agraph: list[str] = []
        cur = "main"

        # Song, plus the clips' own sound where a slot asks for it.
        audio_graph(p, tl, ain, agraph, "amain")

        # Overlays (main section only, so the intro and credits stay clean).
        ctx = OverlayContext(f.width, f.height, f.fps, tl.duration, p.base_dir, vin, _input_offset=0,
                             animatic=self.animatic)
        for j, spec in enumerate(p.overlays):
            ov = self.reg.create("overlays", spec.type, **spec.options)
            nxt = f"ov{j}"
            vgraph.append(ov.filter(ctx, cur, nxt))
            cur = nxt
        credits = self._credits_plan(tl) if p.credits else None
        if credits and p.credits.placement == "overlap":  # roll over the ending footage, under the guides
            cur = self._credits_overlap(vgraph, work, cur, credits)
        if self.animatic:
            vgraph.append(f"[{cur}]{self._burn_ins(tl, work)}[anim]")
            cur = "anim"
        vgraph.append(f"[{cur}]format=yuv420p,setsar=1[vmain]")

        parts = [("vmain", "amain")]
        total = tl.duration
        if p.intro:
            iv, ia, dur = self._intro(vin, vgraph, ain, agraph, work)
            parts.insert(0, (iv, ia))
            total += dur
        if credits and p.credits.placement != "overlap":
            cv, ca = self._credits(vin, vgraph, agraph, work, credits)
            parts.append((cv, ca))
            total += credits.duration

        vout, aout = "vmain", "amain"
        if len(parts) > 1:
            vgraph.append("".join(f"[{v}]" for v, _ in parts) + f"concat=n={len(parts)}:v=1:a=0[vout]")
            agraph.append("".join(f"[{a}]" for _, a in parts) + f"concat=n={len(parts)}:v=0:a=1[aout]")
            vout, aout = "vout", "aout"

        # Sound first: it takes seconds, and a problem with the song shows up before the long picture pass.
        (work / "audio.txt").write_text(";\n".join(agraph), encoding="utf-8")
        sound = work / "soundtrack.m4a"
        a_args = [*(a for inp in ain for a in inp), *filter_script_args("audio.txt"), "-map", f"[{aout}]",
                  "-c:a", "aac", "-b:a", "256k" if not self.animatic else "128k"]
        self._cached(a_args, sound, "audio.txt",
                     lambda: run_ffmpeg([*a_args, sound.name], cwd=work, expected_duration=total, cancel=self.cancel))
        (work / "graph.txt").write_text(";\n".join(vgraph), encoding="utf-8")
        picture = work / "picture.mp4"
        v_args = [*(a for inp in vin for a in inp), *filter_script_args("graph.txt"), "-map", f"[{vout}]", "-an",
                  "-c:v", "libx264", "-preset", f.preset, "-crf", str(f.crf), "-pix_fmt", "yuv420p"]
        self._cached(v_args, picture, "graph.txt",
                     lambda: run_ffmpeg([*v_args, picture.name], cwd=work, expected_duration=total,
                                        on_progress=lambda fr: self._report("final", fr * 0.98), cancel=self.cancel))
        # The guides and credits run on their own clocks; a picture that ended early must not be padded by them.
        self._expect_frames(["-i", picture.name], work, round(total * f.fps) - 1, "the final picture")
        # The picture is already upright. Some FFmpeg builds carry a phone clip's rotation tag (display matrix)
        # through to the encoded picture, and players then turn the whole video on its side: reset it here.
        run_ffmpeg(["-display_rotation", "0", "-i", picture.name, "-i", sound.name, "-map", "0:v", "-map", "1:a",
                    "-c", "copy", "-movflags", "+faststart", str(out_path)],
                   cwd=work, expected_duration=total, on_progress=lambda fr: self._report("final", 0.98 + 0.02 * fr),
                   cancel=self.cancel)

    def _cached(self, args: list[str], dst: Path, script: str, make) -> None:
        if self.cache is None:
            make()
        else:
            self.cache.run(args, dst, script, make)

    def _burn_ins(self, tl: Timeline, work: Path, prefix: str = "bi") -> str:
        """Animatic guides: section strip with playhead, section name, beat ticks, transition names."""
        f = self.fmt
        W, H, D = f.width, f.height, tl.duration
        bar = max(6, H // 40)
        size = max(10, H // 24)
        filters = []
        # Section strip along the bottom, with a playhead.
        for sec in tl.sections:
            x0, x1 = int(sec.start / D * W), int(sec.end / D * W)
            filters.append(f"drawbox=x={x0}:y={H - bar}:w={max(1, x1 - x0)}:h={bar}:color={sec.color}:t=fill")
        # Section name, top-left.
        for si, sec in enumerate(tl.sections):
            bpm = f"  {sec.bpm:.0f} BPM" if sec.bpm else ""
            filters.append(self._text(work, f"sec_{si}.txt", f"{sec.name}{bpm}", size, str(size // 2), str(size // 2),
                                      box=True, enable=f"between(t,{sec.start:.3f},{sec.end:.3f})"))
        # Beat ticks: a dot that flashes on every beat (chunked to keep expressions short).
        beats = [float(b) for b in tl.beats]
        dot = max(8, H // 22)
        for c in range(0, len(beats), 60):
            chunk = beats[c:c + 60]
            en = _enable_any([(b, b + 0.1) for b in chunk])
            filters.append(f"drawbox=x={W - dot - size // 2}:y={size // 2}:w={dot}:h={dot}:color=white:t=fill:enable='{en}'")
        # Transition name at each cut.
        for k, shot in enumerate(tl.shots[:-1]):
            show = max(shot.transition_duration, 0.4)
            filters.append(self._text(work, f"tr_{k}.txt", f"{shot.transition}", size, "(w-text_w)/2",
                                      f"h-{bar}-text_h-{size}", color="yellow", box=True,
                                      enable=f"between(t,{shot.end:.3f},{shot.end + show:.3f})"))
        # Playhead: drawbox can't move over time, so overlay a small bar whose x follows t.
        head = f"color=c=white:s=3x{bar + 3}:r={f.fps}:d={D:.3f}"
        return (",".join(filters) + f"[{prefix}_g];{head}[{prefix}_ph];"
                f"[{prefix}_g][{prefix}_ph]overlay=x='t/{D:.3f}*{W}':y={H - bar - 3}:shortest=1")

    def _intro(self, inputs: list[list[str]], graph: list[str], ainputs: list[list[str]], agraph: list[str],
               work: Path) -> tuple[str, str, float]:
        f = self.fmt
        path = self.p.resolve(self.p.intro.path)
        if not path.exists():  # animatic without the file: a labelled placeholder
            dur = self.p.intro.duration
            draw = self._text(work, "intro.txt", f"INTRO ({path.name})", max(10, f.height // 14),
                              "(w-text_w)/2", "(h-text_h)/2")
            graph.append(f"color=c=#444444:s={f.width}x{f.height}:r={f.fps}:d={dur:.3f},{draw},"
                         f"format=yuv420p,setsar=1,settb=AVTB[iv]")
            agraph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},aformat=sample_fmts=fltp[ia]")
            return "iv", "ia", dur
        info = probe(path)
        idx = len(inputs)
        inputs.append(["-i", str(path)])
        dur = info.duration or 0.0
        graph.append(f"[{idx}:v]{scale_filter(f.width, f.height, f.fps, f.fit)},trim=duration={dur:.3f},"
                     f"settb=AVTB,setpts=PTS-STARTPTS[iv]")
        if info.has_audio:
            ainputs.append(["-i", str(path)])
            agraph.append(f"[{len(ainputs) - 1}:a]{AUDIO_FMT},apad,atrim=duration={dur:.3f},asetpts=PTS-STARTPTS[ia]")
        else:
            agraph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},aformat=sample_fmts=fltp[ia]")
        return "iv", "ia", dur

    def _credits_plan(self, tl: Timeline) -> CreditsPlan:
        c = self.p.credits
        if not self.font:
            raise ValueError("No font found for the credits. Set credits.font to a .ttf file.")
        plan = plan_credits(c, self.fmt.height, self.p.output.height, tl.duration)
        if plan.shortened:
            log.warning("Credits are longer than the video; overlapping only its %.1f s", plan.duration)
        if plan.too_fast:
            log.warning("Credits scroll fast (each line is on screen for %.1f s): set a longer credits duration, "
                        "or 0 for auto", plan.read_seconds)
        return plan

    def _credit_lines(self, work: Path, plan: CreditsPlan, offset: float = 0.0) -> list[str]:
        """One drawtext per line, each drawn only while it's on screen. Outlined so it reads over footage."""
        c = self.p.credits
        t = f"t-{offset:.3f}" if offset else "t"
        border = max(1, plan.fontsize // 16)
        draws = []
        for i, line in enumerate(c.lines):
            if not line.strip():
                continue
            a, b = plan.line_window(i)
            name = f"credit_{i}.txt"
            (work / name).write_text(line, encoding="utf-8")
            draws.append(f"drawtext=fontfile={self.font}:textfile={name}:expansion=none:fontsize={plan.fontsize}:"
                         f"fontcolor={c.color}:borderw={border}:bordercolor=black@0.7:"
                         f"shadowx={border}:shadowy={border}:shadowcolor=black@0.5:"
                         f"x=(w-text_w)/2:y='{plan.line_y(i, t)}':"
                         f"enable='between(t,{a + offset:.3f},{b + offset:.3f})'")
        return draws or ["null"]

    def _credits(self, inputs: list[list[str]], graph: list[str], agraph: list[str], work: Path,
                 plan: CreditsPlan) -> tuple[str, str]:
        """Credits appended after the video, over a color or an image."""
        f, c = self.fmt, self.p.credits
        dur = plan.duration
        fade = min(0.75, dur / 4)
        image = credits_background_image(self.p)
        if image and image.exists():
            idx = len(inputs)
            inputs.append(["-loop", "1", "-framerate", str(f.fps), "-t", f"{dur:.3f}", "-i", str(image)])
            bg = f"[{idx}:v]{scale_filter(f.width, f.height, f.fps, f.fit)},trim=duration={dur:.3f},setpts=PTS-STARTPTS"
        else:
            color = "black" if image else c.background  # animatic without the image
            bg = f"color=c={color}:s={f.width}x{f.height}:r={f.fps}:d={dur:.3f}"
        graph.append(f"{bg},{','.join(self._credit_lines(work, plan))},"
                     f"fade=t=in:d={fade:.3f},fade=t=out:st={dur - fade:.3f}:d={fade:.3f},"
                     f"format=yuv420p,setsar=1,settb=AVTB[cv]")
        agraph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},aformat=sample_fmts=fltp[ca]")
        return "cv", "ca"

    def _credits_overlap(self, graph: list[str], work: Path, cur: str, plan: CreditsPlan) -> str:
        """Credits rolling over the video's last seconds: darken the footage, then draw the lines."""
        f, c = self.fmt, self.p.credits
        start, dur = plan.start, plan.duration
        if c.dim > 0:
            fade = min(1.0, dur / 4)
            graph.append(f"color=c=black:s={f.width}x{f.height}:r={f.fps}:d={dur:.3f},format=yuva420p,"
                         f"colorchannelmixer=aa={c.dim:.3f},fade=t=in:d={fade:.3f}:alpha=1,"
                         f"setpts=PTS+{start:.3f}/TB[cdim]")
            graph.append(f"[{cur}][cdim]overlay=eof_action=pass:repeatlast=0[cdimmed]")
            cur = "cdimmed"
        graph.append(f"[{cur}]{','.join(self._credit_lines(work, plan, offset=start))}[credited]")
        return "credited"


def render(project: Project, **kwargs) -> Path:
    return Renderer(project, **kwargs).render()


def render_animatic(project: Project, **kwargs) -> Path:
    return Renderer(project, animatic=True, **kwargs).render()

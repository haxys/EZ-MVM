"""The render pipeline: analyse -> timeline -> compose each shot -> join shots in segments -> final pass.

Each stage plans its FFmpeg runs as jobs (see jobs.py) and hands them to the Executor, which alone writes
work files, consults the render cache and starts FFmpeg.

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

from .. import render_cache
from ..choreography import INTRO_BACKGROUND, INTRO_SCALE, CreditsSettings, Project, credits_background_image
from ..credits import CreditsPlan, plan_credits
from ..effects import frame_filter, make as make_effect, setpts_expr, shot_context
from ..framing import Placement, align_fraction, continuity, timeline_placements
from ..media import Cancelled, ProbeCatalog, default_font, filter_script_args, probe, raster_image
from ..plugins import Layout, OverlayContext, Registry, TransitionContext, default_registry
from ..render_cache import RenderCache
from ..song import detect_beats
from ..timeline import Timeline, TimelineShot, build_timeline
from ..timeline.fit import misfits
from .audio import audio_graph
from .filters import AUDIO_FMT, Format, _enable_any, fit_filter, pin_kept, scale_filter
from .jobs import Executor, FFmpegJob, Runner

log = logging.getLogger(__name__)


@dataclass
class Progress:
    stage: str
    fraction: float  # overall 0..1


ProgressFn = Callable[[Progress], None]


class Renderer:
    def __init__(self, project: Project, registry: Registry | None = None,
                 on_progress: ProgressFn | None = None, cancel: threading.Event | None = None,
                 workers: int | None = None, keep_temp: bool = False, animatic: bool = False,
                 use_cache: bool = True, runner: Runner | None = None) -> None:
        """`runner` runs one FFmpeg command (default: media.run_ffmpeg); tests pass a recording one."""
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
        self.runner = runner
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
        return build_timeline(self.p, beats, duration, self.reg, footage=footage, catalog=ProbeCatalog())

    # ------------------------------------------------------------------ public
    def render(self) -> Path:
        problems = self.p.validate(animatic=self.animatic)
        if problems:
            raise ValueError("Project is not ready:\n  - " + "\n  - ".join(problems))
        out_path = self.output_path()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        self._report("analyse", 0)
        tl = self.timeline()
        invalid = misfits(tl)
        if invalid and not self.animatic:
            raise ValueError("Project is not ready:\n  - " + "\n  - ".join(invalid))
        for problem in invalid:  # an animatic is a preview: show the edit, flag the problem
            log.warning("%s", problem)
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
        run = Executor(work, self.cache, self.cancel, self.runner)
        try:
            font = self._font_path()
            if font:
                self.font = "font" + font.suffix.lower()
                shutil.copyfile(font, work / self.font)
            places = self.plan_placements(tl)
            shot_files = self._render_shots(tl, run, places)
            main = self._join_shots(tl, shot_files, run, places)
            self._render_final(tl, main, run, out_path)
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

    def _text(self, files: dict[str, str], name: str, text: str, size: int, x: str, y: str, color: str = "white",
              box: bool = False, enable: str | None = None) -> str:
        """A drawtext filter reading its text from a work file (no escaping needed), added to `files`."""
        if not self.font:
            return "null"
        files[name] = text
        f = (f"drawtext=fontfile={self.font}:textfile={name}:expansion=none:fontsize={size}:"
             f"fontcolor={color}:x={x}:y={y}")
        if box:
            f += f":box=1:boxcolor=black@0.55:boxborderw={max(2, size // 4)}"
        if enable:
            f += f":enable='{enable}'"
        return f

    # ------------------------------------------------------------------ stage 1: compose shots
    def _render_shots(self, tl: Timeline, run: Executor, places: list[list[Placement | None]]) -> list[Path]:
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
            job = self.shot_job(i, tl.shots[i], ctx, places[i])
            if run.run(job, prog):
                prog(1.0)
            return run.work / job.output

        with ThreadPoolExecutor(self.workers) as pool:
            return list(pool.map(one, range(total)))

    def shot_job(self, i: int, shot: TimelineShot, ctx=None, placements: Sequence[Placement | None] = ()) -> FFmpegJob:
        """Plan one shot at exact length: every layout panel filled with footage or a placeholder."""
        f = self.fmt
        files: dict[str, str] = {}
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
                align = align_fraction(slot.align)
                tm = slot.time_map
                if tm is not None:
                    # Speed ramp: fast, then slow from the landing beat. Smoothing slow motion is costly, so
                    # it runs after scaling down to the largest panel this footage fills.
                    inputs += ["-ss", f"{tm.start:.3f}", "-t", f"{tm.span(length) + 0.5:.3f}", "-i", str(slot.clip)]
                    big = max(mine, key=lambda pn: pn.w * pn.h)
                    smooth = tm.smooth != "none" and not self.animatic  # previews stay fast
                    pre = ((f"scale={place.w}:{place.h},setsar=1," if place else f"{fit_filter(big.w, big.h, f.fit, align)},")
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
                        geo = fit_filter(pnl.w, pnl.h, f.fit, align)
                    graph.append(f"[{nm}]{geo}{flip}[p{j}_{k}]")
                    labels.append((f"p{j}_{k}", pnl.x, pnl.y))
                    order.append(layer[id(pnl)])
            else:
                for k, pnl in enumerate(mine):
                    text = slot.label
                    size = int(max(10, min(pnl.h / 9, pnl.w * 0.92 / (0.58 * max(len(text), 6)))))
                    border = max(2, min(pnl.w, pnl.h) // 90)
                    draw = self._text(files, f"label_{i}_{j}_{k}.txt", text, size, "(w-text_w)/2", "(h-text_h)/2")
                    if pnl.hflip:
                        draw += "," + self._text(files, f"mirror_{i}_{j}_{k}.txt", "mirrored", max(9, size * 2 // 3),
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

        script = f"shot_{i:04d}.txt"
        files[script] = ";\n".join(graph)
        crf = "16" if not self.animatic else str(self.fmt.crf)
        args = [*inputs, *filter_script_args(script), "-map", "[v]", "-an",
                "-c:v", "libx264", "-preset", "veryfast" if not self.animatic else "ultrafast",
                "-crf", crf, "-g", str(f.fps)]
        return FFmpegJob(args, f"shot_{i:04d}.mp4", length, script, files)

    # ------------------------------------------------------------------ stage 2: join shots
    def _transition(self, tl: Timeline, k: int, left: str, right: str, out: str, origin: float,
                    places: list[list[Placement | None]]) -> str:
        """The filter for the transition out of shot k, with times relative to `origin`."""
        f = self.fmt
        shot = tl.shots[k]
        assert shot.transition is not None  # only called for shots that have one
        trans = self.reg.create("transitions", shot.transition)
        after = tl.shots[k + 1]
        to_panels = tuple(self.reg.create("layouts", after.layout).panels(f.width, f.height))
        from_panels = tuple(self.reg.create("layouts", shot.layout).panels(f.width, f.height))
        # A continued clip keeps its pixels, so only the rest of the frame changes; pin_kept keeps any
        # transition off it.
        changed, kept = continuity(f.width, f.height, from_panels, to_panels, places[k], places[k + 1],
                                   [sl.follows for sl in after.slots], after.layout == shot.layout)
        ctx = TransitionContext(f.width, f.height, f.fps, shot.layout, after.layout, from_panels, to_panels,
                                changed, kept)
        return pin_kept(trans, left, right, out, shot.end - origin, shot.transition_duration, ctx)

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

    @dataclass
    class JoinStep:
        job: FFmpegJob
        frames: int    # exactly this many frames, checked after the run
        what: str      # for the error message
        weight: float  # share of the join stage's progress

    def join_plan(self, tl: Timeline, shots: Sequence[str], places: list[list[Placement | None]],
                  keys: Sequence[str] | None = None) -> list[JoinStep]:
        """Plan joining the shot files (work file names) with their transitions, a few shots per FFmpeg run.

        Segment [a, b) covers output time [start of shot a, start of shot b). A transition into shot a
        starts at that boundary, so the segment also reads shot a-1 to build it, then trims it away.
        Segments are cut on the output's frame grid, so they add up to the exact length. `keys` are the
        shots' render cache keys, for content-defined segment bounds (see `segments`).
        """
        f = self.fmt
        segs = self.segments(tl, keys)
        frame = lambda t: round(t * f.fps)
        bounds = [tl.shots[a].start for a, _ in segs] + [tl.duration]
        steps = []
        for j, (a, b) in enumerate(segs):
            first = a - 1 if a > 0 and tl.shots[a - 1].transition_duration > 0 else a
            origin = tl.shots[first].start
            inputs = [arg for k in range(first, b) for arg in ("-i", shots[k])]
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
            script = f"join_{j:04d}.txt"
            args = [*inputs, *filter_script_args(script), "-map", "[v]", "-an", "-r", str(f.fps),
                    "-c:v", "libx264", "-preset", "veryfast" if not self.animatic else "ultrafast",
                    "-crf", "16" if not self.animatic else str(f.crf), "-g", str(f.fps)]
            job = FFmpegJob(args, f"join_{j:04d}.mp4", count / f.fps, script, {script: ";\n".join(graph)})
            steps.append(self.JoinStep(job, count, f"joined shots {a + 1}-{b}",
                                       sum(tl.shots[k].length for k in range(a, b))))
        return steps

    def _join_shots(self, tl: Timeline, shots: list[Path], run: Executor,
                    places: list[list[Placement | None]]) -> Path:
        """Run the join plan, checking every segment's frame count. Returns the joined picture: one file, or a
        concat listing of the segments."""
        found = [self.cache.keys.get(p.name) for p in shots] if self.cache is not None else []
        keys = [k for k in found if k]
        steps = self.join_plan(tl, [p.name for p in shots], places, keys if found and len(keys) == len(found) else None)
        total = sum(st.weight for st in steps) or 1
        done = [0.0] * len(steps)
        for j, st in enumerate(steps):
            self._check()

            def prog(fr: float, j: int = j) -> None:
                done[j] = fr
                self._report("join", sum(s.weight * d for s, d in zip(steps, done)) / total)

            if run.run(st.job, prog):
                prog(1.0)
            run.expect_frames(["-i", st.job.output], st.frames, st.what)
        if len(steps) == 1:
            return run.work / steps[0].job.output
        listing = "joined.txt"
        run.write({listing: "".join(f"file '{st.job.output}'\n" for st in steps)})
        run.expect_frames(["-f", "concat", "-safe", "0", "-i", listing], round(tl.duration * self.fmt.fps),
                          "the joined picture")
        return run.work / listing

    # ------------------------------------------------------------------ stage 3: assemble
    @dataclass
    class FinalPlan:
        sound: FFmpegJob
        picture: FFmpegJob
        mux: FFmpegJob
        frames: int  # the picture must have at least this many frames

    def _render_final(self, tl: Timeline, main: Path, run: Executor, out_path: Path) -> None:
        plan = self.final_plan(tl, main.name, out_path)
        # Sound first: it takes seconds, and a problem with the song shows up before the long picture pass.
        run.run(plan.sound)
        run.run(plan.picture, lambda fr: self._report("final", fr * 0.98))
        # The guides and credits run on their own clocks; a picture that ended early must not be padded by them.
        run.expect_frames(["-i", plan.picture.output], plan.frames, "the final picture")
        run.run(plan.mux, lambda fr: self._report("final", 0.98 + 0.02 * fr))

    def final_plan(self, tl: Timeline, main: str, out_path: Path) -> FinalPlan:
        """Soundtrack, overlays, animatic guides, intro and credits over the joined video (`main`: a work file,
        or a .txt concat listing of segments), then the two muxed into `out_path`.

        Picture and sound are rendered in separate FFmpeg runs and then muxed. In one graph, FFmpeg 9.0 (the
        build bundled on macOS) stalled the sound's timestamps where the joined picture crossed a segment
        boundary: the soundtrack stopped there while the picture ran on, and players stuttered.
        """
        f, p = self.fmt, self.p
        files: dict[str, str] = {}  # label and credit text the picture's graph reads
        # -reinit_filter 0: segments made from differently tagged clips (colour space, range) change the frame
        # properties at a seam. FFmpeg would rebuild the filters there, restarting setpts' frame count N, so every
        # frame after the seam was stamped over earlier ones and dropped: the picture came out short or froze.
        if main.endswith(".txt"):  # several joined segments: read them back to back as one stream
            vin: list[list[str]] = [["-reinit_filter", "0", "-f", "concat", "-safe", "0", "-i", main]]
        else:
            vin = [["-reinit_filter", "0", "-i", main]]  # work file names keep the command short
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
        placement = p.credits.placement if p.credits else None
        if credits and placement == "overlap":  # roll over the ending footage, under the guides
            cur = self._credits_overlap(vgraph, files, cur, credits)
        if self.animatic:
            vgraph.append(f"[{cur}]{self._burn_ins(tl, files)}[anim]")
            cur = "anim"
        vgraph.append(f"[{cur}]format=yuv420p,setsar=1[vmain]")

        parts = [("vmain", "amain")]
        total = tl.duration
        if p.intro:
            iv, ia, dur = self._intro(vin, vgraph, ain, agraph, files)
            parts.insert(0, (iv, ia))
            total += dur
        if credits and placement != "overlap":
            cv, ca = self._credits(vin, vgraph, agraph, files, credits)
            parts.append((cv, ca))
            total += credits.duration

        vout, aout = "vmain", "amain"
        if len(parts) > 1:
            vgraph.append("".join(f"[{v}]" for v, _ in parts) + f"concat=n={len(parts)}:v=1:a=0[vout]")
            agraph.append("".join(f"[{a}]" for _, a in parts) + f"concat=n={len(parts)}:v=0:a=1[aout]")
            vout, aout = "vout", "aout"

        a_args = [*(a for inp in ain for a in inp), *filter_script_args("audio.txt"), "-map", f"[{aout}]",
                  "-c:a", "aac", "-b:a", "256k" if not self.animatic else "128k"]
        sound = FFmpegJob(a_args, "soundtrack.m4a", total, "audio.txt", {"audio.txt": ";\n".join(agraph)})
        v_args = [*(a for inp in vin for a in inp), *filter_script_args("graph.txt"), "-map", f"[{vout}]", "-an",
                  "-c:v", "libx264", "-preset", f.preset, "-crf", str(f.crf), "-pix_fmt", "yuv420p"]
        picture = FFmpegJob(v_args, "picture.mp4", total, "graph.txt", {**files, "graph.txt": ";\n".join(vgraph)})
        # The picture is already upright. Some FFmpeg builds carry a phone clip's rotation tag (display matrix)
        # through to the encoded picture, and players then turn the whole video on its side: reset it here.
        mux = FFmpegJob(["-display_rotation", "0", "-i", picture.output, "-i", sound.output, "-map", "0:v", "-map",
                         "1:a", "-c", "copy", "-movflags", "+faststart"], str(out_path), total, cached=False)
        return self.FinalPlan(sound, picture, mux, round(total * f.fps) - 1)

    def _burn_ins(self, tl: Timeline, files: dict[str, str], prefix: str = "bi") -> str:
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
            filters.append(self._text(files, f"sec_{si}.txt", f"{sec.name}{bpm}", size, str(size // 2), str(size // 2),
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
            filters.append(self._text(files, f"tr_{k}.txt", f"{shot.transition}", size, "(w-text_w)/2",
                                      f"h-{bar}-text_h-{size}", color="yellow", box=True,
                                      enable=f"between(t,{shot.end:.3f},{shot.end + show:.3f})"))
        # Playhead: drawbox can't move over time, so overlay a small bar whose x follows t.
        head = f"color=c=white:s=3x{bar + 3}:r={f.fps}:d={D:.3f}"
        return (",".join(filters) + f"[{prefix}_g];{head}[{prefix}_ph];"
                f"[{prefix}_g][{prefix}_ph]overlay=x='t/{D:.3f}*{W}':y={H - bar - 3}:shortest=1")

    def _intro(self, inputs: list[list[str]], graph: list[str], ainputs: list[list[str]], agraph: list[str],
               files: dict[str, str]) -> tuple[str, str, float]:
        f = self.fmt
        intro = self.p.intro
        assert intro is not None
        path = self.p.resolve(intro.path)
        if not path.exists():  # animatic without the file: a labelled placeholder
            dur = intro.duration
            draw = self._text(files, "intro.txt", f"INTRO ({path.name})", max(10, f.height // 14),
                              "(w-text_w)/2", "(h-text_h)/2")
            graph.append(f"color=c=#444444:s={f.width}x{f.height}:r={f.fps}:d={dur:.3f},{draw},"
                         f"format=yuv420p,setsar=1,settb=AVTB[iv]")
            agraph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},aformat=sample_fmts=fltp[ia]")
            return "iv", "ia", dur
        if intro.is_image:
            return self._logo_opener(path, inputs, graph, agraph)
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

    def _logo_opener(self, path: Path, inputs: list[list[str]], graph: list[str],
                     agraph: list[str]) -> tuple[str, str, float]:
        """A still image (a logo, transparency kept) centred on a plain background: fades in from black, holds,
        and fades back to black, in silence."""
        f = self.fmt
        intro = self.p.intro
        assert intro is not None
        dur = intro.duration
        scale = INTRO_SCALE if intro.scale is None else intro.scale
        box_w, box_h = (max(2, int(n * scale) // 2 * 2) for n in (f.width, f.height))
        idx = len(inputs)
        inputs.append(["-i", str(raster_image(path, box_w))])
        fade = intro.fade_seconds
        fades = f",fade=t=in:st=0:d={fade:.3f},fade=t=out:st={dur - fade:.3f}:d={fade:.3f}" if fade > 0 else ""
        graph.append(f"[{idx}:v]format=rgba,scale=w={box_w}:h={box_h}:force_original_aspect_ratio=decrease[ilogo]")
        graph.append(f"color=c={intro.background or INTRO_BACKGROUND}:s={f.width}x{f.height}:r={f.fps}:d={dur:.3f}"
                     f"[ibg]")
        graph.append(f"[ibg][ilogo]overlay=x=(W-w)/2:y=(H-h)/2{fades},format=yuv420p,setsar=1,settb=AVTB,"
                     f"setpts=PTS-STARTPTS[iv]")
        agraph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},aformat=sample_fmts=fltp[ia]")
        return "iv", "ia", dur

    @property
    def _credit_settings(self) -> CreditsSettings:
        """The project's credits (only asked for when it has some)."""
        assert self.p.credits is not None
        return self.p.credits

    def _credits_plan(self, tl: Timeline) -> CreditsPlan:
        c = self._credit_settings
        if not self.font:
            raise ValueError("No font found for the credits. Set credits.font to a .ttf file.")
        plan = plan_credits(c, self.fmt.height, self.p.output.height, tl.duration)
        if plan.shortened:
            log.warning("Credits are longer than the video; overlapping only its %.1f s", plan.duration)
        if plan.too_fast:
            log.warning("Credits scroll fast (each line is on screen for %.1f s): set a longer credits duration, "
                        "or 0 for auto", plan.read_seconds)
        return plan

    def _credit_lines(self, files: dict[str, str], plan: CreditsPlan, offset: float = 0.0) -> list[str]:
        """One drawtext per line, each drawn only while it's on screen. Outlined so it reads over footage."""
        c = self._credit_settings
        t = f"t-{offset:.3f}" if offset else "t"
        border = max(1, plan.fontsize // 16)
        draws = []
        for i, line in enumerate(c.lines):
            if not line.strip():
                continue
            a, b = plan.line_window(i)
            name = f"credit_{i}.txt"
            files[name] = line
            draws.append(f"drawtext=fontfile={self.font}:textfile={name}:expansion=none:fontsize={plan.fontsize}:"
                         f"fontcolor={c.color}:borderw={border}:bordercolor=black@0.7:"
                         f"shadowx={border}:shadowy={border}:shadowcolor=black@0.5:"
                         f"x=(w-text_w)/2:y='{plan.line_y(i, t)}':"
                         f"enable='between(t,{a + offset:.3f},{b + offset:.3f})'")
        return draws or ["null"]

    def _credits(self, inputs: list[list[str]], graph: list[str], agraph: list[str], files: dict[str, str],
                 plan: CreditsPlan) -> tuple[str, str]:
        """Credits appended after the video, over a color or an image."""
        f, c = self.fmt, self._credit_settings
        dur = plan.duration
        fade = min(0.75, dur / 4)
        image = credits_background_image(self.p)
        if image and image.exists():
            idx = len(inputs)
            image = raster_image(image, f.width)
            inputs.append(["-loop", "1", "-framerate", str(f.fps), "-t", f"{dur:.3f}", "-i", str(image)])
            bg = f"[{idx}:v]{scale_filter(f.width, f.height, f.fps, f.fit)},trim=duration={dur:.3f},setpts=PTS-STARTPTS"
        else:
            color = "black" if image else c.background  # animatic without the image
            bg = f"color=c={color}:s={f.width}x{f.height}:r={f.fps}:d={dur:.3f}"
        graph.append(f"{bg},{','.join(self._credit_lines(files, plan))},"
                     f"fade=t=in:d={fade:.3f},fade=t=out:st={dur - fade:.3f}:d={fade:.3f},"
                     f"format=yuv420p,setsar=1,settb=AVTB[cv]")
        agraph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},aformat=sample_fmts=fltp[ca]")
        return "cv", "ca"

    def _credits_overlap(self, graph: list[str], files: dict[str, str], cur: str, plan: CreditsPlan) -> str:
        """Credits rolling over the video's last seconds: darken the footage, then draw the lines."""
        f, c = self.fmt, self._credit_settings
        start, dur = plan.start, plan.duration
        if c.dim > 0:
            fade = min(1.0, dur / 4)
            graph.append(f"color=c=black:s={f.width}x{f.height}:r={f.fps}:d={dur:.3f},format=yuva420p,"
                         f"colorchannelmixer=aa={c.dim:.3f},fade=t=in:d={fade:.3f}:alpha=1,"
                         f"setpts=PTS+{start:.3f}/TB[cdim]")
            graph.append(f"[{cur}][cdim]overlay=eof_action=pass:repeatlast=0[cdimmed]")
            cur = "cdimmed"
        graph.append(f"[{cur}]{','.join(self._credit_lines(files, plan, offset=start))}[credited]")
        return "credited"


def render(project: Project, **kwargs) -> Path:
    return Renderer(project, **kwargs).render()


def render_animatic(project: Project, **kwargs) -> Path:
    return Renderer(project, animatic=True, **kwargs).render()

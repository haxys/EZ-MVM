"""Batch pre-processing: split every video in a folder into one clip per scene (at its existing hard cuts).

Two FFmpeg passes per video: a fast low-res decode that feeds a SceneDetector plugin, then one split pass
through the segment muxer.

Splitting modes:
* accurate (default): re-encodes with x264 and forces a keyframe at every cut, so each clip starts on
  exactly the right frame. Slower, and a (high-quality) generation loss.
* fast: stream copy. No quality loss and very quick, but a copy can only start on an existing keyframe, so
  each cut moves to the next keyframe after it; clips may start late and end with the next scene's first
  frames. Fine for footage whose encoder put keyframes on scene changes, which many do.
"""

from __future__ import annotations

import csv
import logging
import re
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .media import _NO_WINDOW, Cancelled, FFmpegError, ffmpeg_exe, ffmpeg_major_version, probe, run_ffmpeg
from .plugins import Registry, SceneDetector, default_registry

log = logging.getLogger(__name__)

VIDEO_EXTS = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts",
              ".wmv", ".flv", ".3gp"}
CLIP_RE = "{stem}_scene{num:03d}{ext}"
_PTS_RE = re.compile(r"\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:\s*(-?[\d.]+(?:e-?\d+)?)")

#: on_progress(fraction 0..1, message)
Progress = Callable[[float, str], None]


@dataclass
class SplitOptions:
    detector: str = "adaptive"
    detector_options: dict = field(default_factory=dict)   # e.g. threshold, min_score, min_length
    accurate: bool = True       # re-encode for frame-accurate cuts; False = stream copy (fast, keyframe-bound)
    recursive: bool = False     # also process sub-folders, mirroring them in the output
    overwrite: bool = False     # redo videos that already have clips in the output folder
    dry_run: bool = False       # detect and report only; write nothing
    crf: int = 17               # x264 quality for accurate mode (visually lossless; these are source clips)
    preset: str = "veryfast"


@dataclass
class VideoResult:
    source: Path
    cuts: list[float]
    duration: float | None
    clips: list[Path] = field(default_factory=list)
    skipped: str | None = None   # reason, if the video was not processed
    error: str | None = None


# --------------------------------------------------------------------------- folders
def check_folders(input_dir: str | Path, output_dir: str | Path) -> tuple[Path, Path]:
    src = Path(input_dir).expanduser().resolve()
    dst = Path(output_dir).expanduser().resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"Input folder not found: {src}")
    if src == dst:
        raise ValueError("The output folder must be different from the input folder.")
    if dst.exists() and not dst.is_dir():
        raise ValueError(f"Output path is a file, not a folder: {dst}")
    return src, dst


def find_videos(src: Path, recursive: bool = False, exclude: Path | None = None) -> list[Path]:
    paths = src.rglob("*") if recursive else src.iterdir()
    out = []
    for p in paths:
        if not p.is_file() or p.suffix.lower() not in VIDEO_EXTS or p.name.startswith("."):
            continue
        if exclude is not None and exclude in p.resolve().parents:
            continue  # never re-split our own output when it sits inside the input folder
        out.append(p)
    return sorted(out, key=lambda p: str(p).lower())


# --------------------------------------------------------------------------- detection
def analysis_frames(path: str | Path, size: tuple[int, int], cancel: threading.Event | None = None,
                    on_time: Callable[[float], None] | None = None) -> Iterator[tuple[float, np.ndarray]]:
    """Decode `path` to small RGB frames, each with its presentation time (works for variable frame rate)."""
    w, h = size
    passthrough = ["-fps_mode", "passthrough"] if ffmpeg_major_version() >= 5 else ["-vsync", "0"]
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "info", "-i", str(path), "-map", "0:v:0",
           "-an", "-sn", "-dn", "-vf", f"scale={w}:{h}:flags=area,showinfo", *passthrough,
           "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
    times: list[float] = []
    tail: list[str] = []
    cond = threading.Condition()
    done = [False]

    def read_stderr() -> None:
        assert proc.stderr is not None
        for raw in proc.stderr:
            line = raw.decode(errors="replace")
            m = _PTS_RE.search(line)
            with cond:
                if m:
                    times.append(float(m.group(1)))
                    cond.notify_all()
                else:
                    tail.append(line)
                    del tail[:-30]
        with cond:
            done[0] = True
            cond.notify_all()

    reader = threading.Thread(target=read_stderr, daemon=True)
    reader.start()
    frame_bytes = w * h * 3
    assert proc.stdout is not None
    i = 0
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            with cond:  # showinfo logs a frame before the encoder writes it; wait for its timestamp
                cond.wait_for(lambda: len(times) > i or done[0], timeout=10)
                t = times[i] if len(times) > i else (times[-1] if times else 0.0)
            if on_time:
                on_time(t)
            yield t, np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3)
            i += 1
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        reader.join(timeout=5)
    if proc.returncode not in (0, None) and i == 0:
        raise FFmpegError(f"Could not decode video {path}:\n{''.join(tail).strip()}")


def make_detector(options: SplitOptions, registry: Registry | None = None) -> SceneDetector:
    reg = registry or default_registry()
    det = reg.create("scene_detectors", options.detector, **options.detector_options)
    assert isinstance(det, SceneDetector)
    return det


def detect_cuts(path: str | Path, detector: SceneDetector, cancel: threading.Event | None = None,
                on_progress: Callable[[float], None] | None = None) -> tuple[list[float], float | None]:
    """Return (scene start times excluding 0, duration) for one video."""
    info = probe(path)
    if not info.has_video:
        raise ValueError(f"{path} has no video stream")
    duration = info.duration

    def on_time(t: float) -> None:
        if on_progress and duration:
            on_progress(max(0.0, min(1.0, t / duration)))

    cuts = detector.detect(analysis_frames(path, detector.analysis_size, cancel, on_time), duration)
    return [c for c in cuts if c > 0 and (duration is None or c < duration)], duration


# --------------------------------------------------------------------------- splitting
def clip_paths(out_dir: Path, source: Path, count: int, accurate: bool) -> list[Path]:
    ext = ".mp4" if accurate else source.suffix.lower()
    return [out_dir / CLIP_RE.format(stem=source.stem, num=n + 1, ext=ext) for n in range(count)]


def existing_clips(out_dir: Path, source: Path) -> list[Path]:
    if not out_dir.is_dir():
        return []
    pat = re.compile(re.escape(source.stem) + r"_scene\d{3,}\.[^.]+$")
    return sorted(p for p in out_dir.iterdir() if pat.fullmatch(p.name))


def split_video(source: Path, cuts: list[float], out_dir: Path, options: SplitOptions,
                duration: float | None = None, cancel: threading.Event | None = None,
                on_progress: Callable[[float], None] | None = None) -> list[Path]:
    """Write one clip per scene. With no cuts the whole video becomes a single clip."""
    out_dir.mkdir(parents=True, exist_ok=True)
    clips = clip_paths(out_dir, source, len(cuts) + 1, options.accurate)
    ext = clips[0].suffix
    pattern = str(out_dir / f"{source.stem.replace('%', '%%')}_scene%03d{ext}")  # FFmpeg numbers the files
    args = ["-i", str(source), "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn"]
    if options.accurate:
        args += ["-c:v", "libx264", "-preset", options.preset, "-crf", str(options.crf), "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "256k"]
        if cuts:
            args += ["-force_key_frames", ",".join(f"{t:.6f}" for t in cuts)]
        args += ["-segment_format_options", "movflags=+faststart"]
    else:
        args += ["-c", "copy"]
    args += ["-f", "segment", "-reset_timestamps", "1", "-segment_start_number", "1"]
    if cuts:
        args += ["-segment_times", ",".join(f"{t:.6f}" for t in cuts)]
    else:
        args += ["-segment_time", str(10 ** 7)]  # one segment
    args.append(pattern)
    run_ffmpeg(args, expected_duration=duration, on_progress=on_progress, cancel=cancel)
    written = [p for p in clips if p.exists()]
    # Stream copy can merge scenes that share a keyframe interval, leaving fewer files than scenes.
    return written


def _unused(path: Path) -> Path:
    n = 2
    out = path
    while out.exists():
        out = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return out


def part_names(source: Path, count: int, ext: str) -> list[str]:
    """`clip_a.mp4`, `clip_b.mp4`, ... (`clip_part01.mp4`, ... past 26 parts)."""
    if count <= 26:
        return [f"{source.stem}_{chr(97 + k)}{ext}" for k in range(count)]
    return [f"{source.stem}_part{k + 1:02d}{ext}" for k in range(count)]


def cut_clip(source: str | Path, cuts: list[float], out_dir: str | Path | None = None,
             options: SplitOptions | None = None, cancel: threading.Event | None = None,
             on_progress: Callable[[float], None] | None = None) -> list[Path]:
    """Cut one video into parts at chosen times (seconds into it), e.g. at a scene cut the detector missed.

    The parts go next to the source (or in `out_dir`) as `<name>_a`, `<name>_b`, ...; existing files are never
    overwritten (a number is added instead) and the source is left as it is. Frame-accurate by default
    (re-encoded, see the module notes), so each part starts on exactly the chosen frame.
    """
    source = Path(source)
    options = options or SplitOptions()
    info = probe(source)
    duration = info.duration
    cuts = sorted({round(float(c), 6) for c in cuts})
    if not cuts:
        raise ValueError("Choose where to cut the clip.")
    frame = 1.0 / (info.fps or 30.0)
    if cuts[0] < frame or (duration and cuts[-1] > duration - frame):
        raise ValueError("A cut must leave at least one frame on each side.")
    out_dir = Path(out_dir) if out_dir is not None else source.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    import tempfile
    with tempfile.TemporaryDirectory(prefix=".ezmvm-cut-", dir=out_dir) as tmp:
        written = split_video(source, cuts, Path(tmp), options, duration, cancel, on_progress)
        if len(written) != len(cuts) + 1:
            raise FFmpegError(f"Expected {len(cuts) + 1} parts but got {len(written)} (a fast, keyframe-bound "
                              "cut can merge parts; use an accurate cut).")
        out = []
        for part, name in zip(written, part_names(source, len(written), written[0].suffix)):
            dst = _unused(out_dir / name)
            part.replace(dst)
            out.append(dst)
    return out


def batch_split(input_dir: str | Path, output_dir: str | Path, options: SplitOptions | None = None, *,
                registry: Registry | None = None, on_progress: Progress | None = None,
                cancel: threading.Event | None = None) -> list[VideoResult]:
    """Split every video in `input_dir` into scene clips under `output_dir`. Returns one result per video."""
    options = options or SplitOptions()
    src, dst = check_folders(input_dir, output_dir)
    detector = make_detector(options, registry)  # fail early on a bad detector name or option
    videos = find_videos(src, options.recursive, exclude=dst)
    results: list[VideoResult] = []
    n = max(1, len(videos))
    if not videos:
        log.info("No videos found in %s", src)

    def report(k: int, frac: float, msg: str) -> None:
        if on_progress:
            on_progress(min(1.0, (k + frac) / n), msg)

    for k, video in enumerate(videos):
        rel = video.relative_to(src)
        out_dir = dst / rel.parent
        res = VideoResult(video, [], None)
        results.append(res)
        old = existing_clips(out_dir, video)
        if old and not options.overwrite and not options.dry_run:
            res.skipped = f"already split ({len(old)} clips); use overwrite to redo"
            log.info("%s: skipped, %s", rel, res.skipped)
            report(k, 1.0, f"Skipped {rel}")
            continue
        try:
            detector = make_detector(options, registry)  # fresh state per video
            split_share = 0.0 if options.dry_run else (0.5 if options.accurate else 0.1)
            res.cuts, res.duration = detect_cuts(
                video, detector, cancel, lambda f: report(k, f * (1 - split_share), f"Finding scenes in {rel}"))
            log.info("%s: %d scenes", rel, len(res.cuts) + 1)
            if options.dry_run:
                continue
            for p in old:
                p.unlink()
            res.clips = split_video(
                video, res.cuts, out_dir, options, res.duration, cancel,
                lambda f: report(k, (1 - split_share) + f * split_share, f"Writing clips from {rel}"))
        except Cancelled:
            raise
        except Exception as exc:  # one bad file must not stop the batch
            res.error = str(exc).strip().splitlines()[-1] if str(exc).strip() else type(exc).__name__
            log.warning("%s: failed: %s", rel, res.error)
        report(k, 1.0, f"Done {rel}")

    if not options.dry_run and any(r.clips for r in results):
        write_manifest(dst / "scenes.csv", results, dst)
    return results


def write_manifest(path: Path, results: list[VideoResult], root: Path) -> None:
    """A CSV of where every clip came from: source file and its start and end time there."""
    rows = []
    if path.exists():  # keep rows for videos skipped this run
        with path.open(newline="", encoding="utf-8") as fh:
            redone = {str(r.source) for r in results if r.clips}
            rows = [row for row in csv.DictReader(fh) if row.get("source") not in redone]
    for r in results:
        if not r.clips:
            continue
        bounds = [0.0, *r.cuts, r.duration if r.duration is not None else float("nan")]
        for i, clip in enumerate(r.clips):
            end = bounds[i + 1] if i + 1 < len(bounds) else bounds[-1]
            rows.append({"clip": str(clip.relative_to(root)), "source": str(r.source),
                         "start": f"{bounds[i]:.3f}", "end": f"{end:.3f}"})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["clip", "source", "start", "end"])
        w.writeheader()
        w.writerows(rows)

"""Thin wrappers around the FFmpeg binary: locating it, probing files, decoding audio, running jobs."""

from __future__ import annotations

import atexit
import functools
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from .footage import ClipFacts, shape_of_size

log = logging.getLogger(__name__)

# Hide the console window that would otherwise flash up for every FFmpeg call from the GUI on Windows.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


class FFmpegError(RuntimeError):
    pass


class Cancelled(Exception):
    pass


@functools.lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    """Find FFmpeg: $EZMVM_FFMPEG, then the bundled imageio-ffmpeg binary, then PATH."""
    override = os.environ.get("EZMVM_FFMPEG")
    if override:
        return override
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # pragma: no cover - only when the bundled binary is missing
        found = shutil.which("ffmpeg")
        if found:
            return found
    raise FFmpegError("FFmpeg not found. Re-run the install script, or set EZMVM_FFMPEG to an ffmpeg binary.")


@dataclass(frozen=True)
class MediaInfo:
    path: Path
    duration: float | None
    has_video: bool
    has_audio: bool
    width: int | None = None
    height: int | None = None
    rotation: int = 0          # display rotation in degrees (phones store vertical video sideways)
    fps: float | None = None   # nominal frame rate of the video stream

    @property
    def display_size(self) -> tuple[int, int] | None:
        """Width and height as the video is shown, after applying its rotation."""
        if not self.width or not self.height:
            return None
        if self.rotation % 180:
            return self.height, self.width
        return self.width, self.height

    @property
    def orientation(self) -> str | None:
        """'vertical', 'horizontal' or 'square' (within 5%), as displayed."""
        size = self.display_size
        if size is None:
            return None
        return shape_of_size(*size)


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_RE = re.compile(r"Stream #\S+.*?: Video:.*?(\d{2,5})x(\d{2,5})")
_FPS_RE = re.compile(r"Stream #\S+.*?: Video:.*?(\d+(?:\.\d+)?) fps")
_AUDIO_RE = re.compile(r"Stream #\S+.*?: Audio:")
_ROTATION_RE = re.compile(r"(?:rotation of (-?\d+(?:\.\d+)?) degrees|rotate\s*:\s*(-?\d+))")


def cache_dir() -> Path:
    """Where EZ-MVM keeps caches that outlive the app (probe results, thumbnails): $EZMVM_CACHE_DIR,
    else the platform's per-user cache folder."""
    override = os.environ.get("EZMVM_CACHE_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "ezmvm"


def file_key(path: str | Path) -> str:
    """Identifies a file's current content cheaply: absolute path, modification time and size.
    Raises FileNotFoundError for a missing file."""
    p = Path(path)
    st = p.stat()
    return f"{os.path.abspath(p)}|{st.st_mtime_ns}|{st.st_size}"


SVG_SUFFIXES = (".svg", ".svgz")


def raster_image(path: str | Path, width: int) -> Path:
    """A still image FFmpeg can read, sharp at `width` pixels wide.

    SVGs are drawn (transparency kept) to a PNG in <cache_dir>/images, named by the SVG's file_key and the width,
    so the same logo at the same size is drawn once and the render cache sees a stable input. FFmpeg can't be
    relied on for SVG: only some builds include librsvg. Other images come back unchanged; FFmpeg reads PNG and
    WebP transparency itself.
    """
    path = Path(path)
    if path.suffix.lower() not in SVG_SUFFIXES:
        return path
    import hashlib

    import resvg_py

    width = max(2, int(width))
    name = hashlib.sha1(f"{file_key(path)}|{width}".encode()).hexdigest()[:20] + ".png"
    out = cache_dir() / "images" / name
    if not out.exists():
        try:
            png = resvg_py.svg_to_bytes(svg_path=str(path), width=width)
        except ValueError as e:
            raise ValueError(f"Couldn't draw {path.name}: {e}") from None
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(bytes(png))
        os.replace(tmp, out)
    return out


class _ProbeCache:
    """probe() results by file_key, in memory and in <cache_dir>/probe.json (saved at exit).

    Probing spawns FFmpeg (tens of milliseconds per clip, more on macOS/Windows), and the GUI probes every
    clip whenever the timeline is shown, so a project with hundreds of clips re-probed on every tab switch
    once a small LRU cache overflowed. Keying by mtime and size means an edited file is probed again.
    """

    VERSION = 1

    def __init__(self) -> None:
        self.mem: dict[str, dict] = {}
        self.loaded_from: Path | None = None
        self.dirty = False
        self.lock = threading.Lock()

    def _file(self) -> Path:
        return cache_dir() / "probe.json"

    def _load(self) -> None:
        f = self._file()
        if self.loaded_from == f:
            return
        self.loaded_from = f
        try:
            import json
            data = json.loads(f.read_text("utf-8"))
            if data.get("version") == self.VERSION:
                self.mem.update(data.get("entries", {}))
        except (OSError, ValueError):
            pass

    def get(self, key: str) -> dict | None:
        with self.lock:
            self._load()
            return self.mem.get(key)

    def put(self, key: str, fields: dict) -> None:
        with self.lock:
            self.mem[key] = fields
            self.dirty = True

    def save(self) -> None:
        with self.lock:
            if not self.dirty:
                return
            try:
                import json
                f = self._file()
                f.parent.mkdir(parents=True, exist_ok=True)
                live = {k: v for k, v in self.mem.items() if Path(k.rsplit("|", 2)[0]).exists()}
                tmp = f.with_suffix(".tmp")
                tmp.write_text(json.dumps({"version": self.VERSION, "entries": live}), "utf-8")
                os.replace(tmp, f)
                self.dirty = False
            except OSError:
                pass

    def clear(self) -> None:
        with self.lock:
            self.mem.clear()
            self.loaded_from = None
            self.dirty = False


_probe_cache = _ProbeCache()
atexit.register(_probe_cache.save)


def probe(path: str | Path) -> MediaInfo:
    """Probe a media file (cached by path, modification time and size; see _ProbeCache)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    key = file_key(path)
    fields = _probe_cache.get(key)
    if fields is None:
        info = _probe(path)
        fields = {k: getattr(info, k) for k in ("duration", "has_video", "has_audio", "width", "height",
                                                "rotation", "fps")}
        _probe_cache.put(key, fields)
    return MediaInfo(path=path, **fields)


# Like functools caches have:
probe.cache_clear = _probe_cache.clear  # type: ignore[attr-defined]
probe.save_cache = _probe_cache.save  # type: ignore[attr-defined]


class ProbeCatalog:
    """FootageCatalog backed by the files on disk: FFmpeg probes, cached per file (see `probe`)."""

    def exists(self, path: Path) -> bool:
        return Path(path).exists()

    def facts(self, path: Path) -> ClipFacts:
        info = probe(path)
        return ClipFacts(info.duration, info.has_video, info.orientation or "horizontal")


def _probe(path: Path) -> MediaInfo:
    """Probe a media file. imageio-ffmpeg ships no ffprobe, so this parses `ffmpeg -i` output."""
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        capture_output=True, text=True, errors="replace", creationflags=_NO_WINDOW,
    )
    err = proc.stderr
    duration = None
    if m := _DURATION_RE.search(err):
        h, mnt, s = m.groups()
        duration = int(h) * 3600 + int(mnt) * 60 + float(s)
    vm = _VIDEO_RE.search(err)
    fm = _FPS_RE.search(err)
    return MediaInfo(
        path=path,
        duration=duration,
        has_video=vm is not None,
        has_audio=_AUDIO_RE.search(err) is not None,
        width=int(vm.group(1)) if vm else None,
        height=int(vm.group(2)) if vm else None,
        rotation=_rotation(err),
        fps=float(fm.group(1)) if fm else None,
    )


def _rotation(err: str) -> int:
    m = _ROTATION_RE.search(err)
    if not m:
        return 0
    return int(round(float(m.group(1) or m.group(2)))) % 360


def decode_audio(path: str | Path, sr: int = 22050, start: float = 0.0, duration: float | None = None) -> np.ndarray:
    """Decode audio to a mono float32 array at `sr` Hz."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)
    if proc.returncode != 0:
        raise FFmpegError(f"Could not decode audio from {path}:\n{proc.stderr.decode(errors='replace')}")
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def run_ffmpeg(
    args: Sequence[str],
    *,
    cwd: str | Path | None = None,
    expected_duration: float | None = None,
    on_progress: Callable[[float], None] | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """Run FFmpeg with `args`, reporting progress (0..1) from its -progress stream."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-loglevel", "warning", "-progress", "pipe:1", "-nostats",
           *args]
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", creationflags=_NO_WINDOW,
    )
    stderr_chunks: list[str] = []
    stderr = proc.stderr
    assert stderr is not None
    drain = threading.Thread(target=lambda: stderr_chunks.append(stderr.read()), daemon=True)
    drain.start()
    assert proc.stdout is not None
    for line in proc.stdout:
        if cancel is not None and cancel.is_set():
            proc.kill()
            proc.wait()
            raise Cancelled()
        if on_progress and expected_duration and line.startswith("out_time_us="):
            try:
                t = int(line.split("=", 1)[1]) / 1e6
            except ValueError:
                continue
            on_progress(max(0.0, min(1.0, t / expected_duration)))
    proc.wait()
    drain.join()
    if proc.returncode != 0:
        raise FFmpegError(f"FFmpeg failed ({proc.returncode}):\n{''.join(stderr_chunks).strip()}")
    # FFmpeg can finish "successfully" after a read error (it treats it as the end of the input), so keep its
    # warnings visible: a bad render then says why.
    warnings = list(dict.fromkeys(line.strip() for line in "".join(stderr_chunks).splitlines() if line.strip()))
    for line in warnings[:20]:
        log.warning("FFmpeg: %s", line)
    if len(warnings) > 20:
        log.warning("FFmpeg: ... and %d more warnings", len(warnings) - 20)
    if on_progress:
        on_progress(1.0)


def count_frames(args: Sequence[str], cwd: str | Path | None = None) -> int:
    """Video frames FFmpeg reads from an input (given as input args, e.g. ["-i", "x.mp4"]), without decoding."""
    proc = subprocess.run([ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error", *args, "-map", "0:v:0",
                           "-c", "copy", "-f", "framecrc", "-"], cwd=cwd, capture_output=True, text=True,
                          errors="replace", creationflags=_NO_WINDOW)
    if proc.returncode != 0:
        raise FFmpegError(f"Could not read {' '.join(args)}:\n{proc.stderr.strip()}")
    return sum(1 for line in proc.stdout.splitlines() if line and not line.startswith("#"))


@functools.lru_cache(maxsize=1)
def ffmpeg_major_version() -> int:
    out = subprocess.run([ffmpeg_exe(), "-hide_banner", "-version"], capture_output=True, text=True,
                         errors="replace", creationflags=_NO_WINDOW).stdout
    m = re.search(r"version\s+n?(\d+)\.", out)
    return int(m.group(1)) if m else 99  # git builds report no number; assume modern


def filter_script_args(path: str) -> list[str]:
    """Args that read a filtergraph from a file (avoids Windows' command-line length limit)."""
    if ffmpeg_major_version() >= 7:
        return ["-/filter_complex", path]
    return ["-filter_complex_script", path]


def default_font() -> Path | None:
    """Best-effort lookup of a system TrueType font for text rendering."""
    candidates = {
        "win32": [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"],
        "darwin": ["/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
                   "/System/Library/Fonts/Helvetica.ttc"],
    }.get(sys.platform, ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                         "/usr/share/fonts/TTF/DejaVuSans.ttf",
                         "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"])
    for c in candidates:
        if Path(c).exists():
            return Path(c)
    if shutil.which("fc-match"):
        out = subprocess.run(["fc-match", "-f", "%{file}", "sans"], capture_output=True, text=True).stdout.strip()
        if out and Path(out).exists():
            return Path(out)
    return None


def thumbnail(path: str | Path, dst: str | Path, width: int = 192) -> Path:
    """Save one representative frame of a video (about a third of the way in) as an image."""
    info = probe(path)
    at = min(5.0, (info.duration or 0) / 3)
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{at:.2f}", "-i", str(path),
         "-frames:v", "1", "-vf", f"scale={width}:-2", str(dst)],
        capture_output=True, creationflags=_NO_WINDOW)
    if proc.returncode != 0:
        raise FFmpegError(proc.stderr.decode(errors="replace"))
    return Path(dst)

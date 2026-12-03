"""Thin wrappers around the FFmpeg binary: locating it, probing files, decoding audio, running jobs."""

from __future__ import annotations

import functools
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
        ratio = size[0] / size[1]
        return "square" if 0.95 <= ratio <= 1.05 else ("vertical" if ratio < 1 else "horizontal")


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_RE = re.compile(r"Stream #\S+.*?: Video:.*?(\d{2,5})x(\d{2,5})")
_FPS_RE = re.compile(r"Stream #\S+.*?: Video:.*?(\d+(?:\.\d+)?) fps")
_AUDIO_RE = re.compile(r"Stream #\S+.*?: Audio:")
_ROTATION_RE = re.compile(r"(?:rotation of (-?\d+(?:\.\d+)?) degrees|rotate\s*:\s*(-?\d+))")


@functools.lru_cache(maxsize=512)
def probe(path: str | Path) -> MediaInfo:
    """Probe a media file. imageio-ffmpeg ships no ffprobe, so this parses `ffmpeg -i` output."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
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
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats", *args]
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", creationflags=_NO_WINDOW,
    )
    stderr_chunks: list[str] = []
    drain = threading.Thread(target=lambda: stderr_chunks.append(proc.stderr.read()), daemon=True)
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
    if on_progress:
        on_progress(1.0)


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

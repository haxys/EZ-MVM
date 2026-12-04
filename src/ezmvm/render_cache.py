"""Reuse rendered pieces (shots, joined segments, the final picture and sound) across renders.

Every FFmpeg run of a render writes one file from inputs that are fully described by its command line,
its filter script and the files those name. A piece's key hashes all of that:

- the command line, with each input replaced by what identifies its content: a source file (clip, song,
  logo) by path, modification time and size; a piece made earlier in this render by its own key;
- the filter script and every work file it names (label text, the font), again with earlier pieces
  replaced by their keys;
- the FFmpeg binary and a cache version.

So a key changes whenever anything that could change the output does, and an edit re-renders only the
shots it touches, the segments holding them, and the final passes. Pieces live in
<cache_dir>/renders and the oldest are removed once the folder passes its size limit
(EZMVM_RENDER_CACHE_GB, default 10; 0 turns the cache off).
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Callable, Sequence

from . import __version__
from .media import cache_dir, ffmpeg_exe, file_key

log = logging.getLogger(__name__)

CACHE_VERSION = "1"
DEFAULT_LIMIT_GB = 10.0


def limit_bytes() -> int:
    try:
        gb = float(os.environ.get("EZMVM_RENDER_CACHE_GB", DEFAULT_LIMIT_GB))
    except ValueError:
        gb = DEFAULT_LIMIT_GB
    return int(max(0.0, gb) * 1024**3)


def folder() -> Path:
    return cache_dir() / "renders"


def size_bytes() -> int:
    d = folder()
    return sum(p.stat().st_size for p in d.glob("*.*")) if d.exists() else 0


def clear() -> int:
    """Delete every cached piece; returns the bytes freed."""
    freed = size_bytes()
    shutil.rmtree(folder(), ignore_errors=True)
    return freed


def prune(limit: int | None = None) -> None:
    """Remove the least recently used pieces until the folder fits the limit."""
    limit = limit_bytes() if limit is None else limit
    d = folder()
    if not d.exists():
        return
    files = sorted((p for p in d.glob("*.*") if not p.name.endswith(".part")), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in files)
    for p in files:
        if total <= limit:
            break
        total -= p.stat().st_size
        p.unlink(missing_ok=True)


class RenderCache:
    """One render's view of the cache: remembers the key of every piece it produced or reused."""

    def __init__(self, work: Path, enabled: bool = True) -> None:
        self.work = work
        self.enabled = enabled and limit_bytes() > 0
        self.keys: dict[str, str] = {}  # work file name -> key of its content
        self.hits = self.misses = 0
        self._lock = threading.Lock()
        try:
            self._ffmpeg = file_key(ffmpeg_exe())
        except OSError:
            self._ffmpeg = ffmpeg_exe()

    def _work_text(self, name: str) -> str:
        """A work file's content for hashing, with earlier pieces it names replaced by their keys."""
        path = self.work / name
        if name in self.keys:
            return self.keys[name]
        data = path.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:  # binary (a font): its bytes are its identity
            return hashlib.sha256(data).hexdigest()
        for piece, key in self.keys.items():
            text = text.replace(piece, key)
        return text

    def key(self, args: Sequence[str], script: str | None = None) -> str:
        h = hashlib.sha256()
        h.update(f"{CACHE_VERSION}|{__version__}|{self._ffmpeg}\n".encode())
        work_files = {p.name for p in self.work.iterdir() if p.is_file()}
        prev = ""
        for a in args:
            if prev == "-i" and a not in self.keys and a not in work_files and not (
                    os.path.isabs(a) and os.path.isfile(a)):
                h.update(os.urandom(16))  # an input we can't identify: never reuse what it makes
            prev = a
            if a in self.keys:
                h.update(f"piece:{self.keys[a]}\n".encode())
            elif a in work_files:
                h.update(f"work:{self._work_text(a)}\n".encode())
            elif os.path.isabs(a) and os.path.isfile(a):
                h.update(f"file:{file_key(a)}\n".encode())
            else:
                h.update(f"arg:{a}\n".encode())
        if script is not None:
            text = (self.work / script).read_text(encoding="utf-8")
            h.update(b"script:" + self._work_text(script).encode() + b"\n")
            for name in sorted(work_files):  # label text files, the font...
                if name != script and name not in self.keys and name in text:
                    h.update(f"uses:{name}:{self._work_text(name)}\n".encode())
        return h.hexdigest()

    def run(self, args: Sequence[str], dst: Path, script: str | None, produce: Callable[[], None]) -> bool:
        """Make `dst` (a work file) from the cache, or by calling `produce` and then caching it. Returns True
        on a cache hit. `args` are the FFmpeg arguments that make it (inputs, options; not the output)."""
        k = self.key(args, script)
        stored = folder() / f"{k}{dst.suffix}"
        if self.enabled and stored.exists():
            try:
                _place(stored, dst)
                os.utime(stored)  # recently used: pruned last
                with self._lock:
                    self.keys[dst.name] = k
                    self.hits += 1
                return True
            except OSError as exc:
                log.debug("Render cache read failed for %s: %s", dst.name, exc)
        produce()
        with self._lock:
            self.keys[dst.name] = k
            self.misses += 1
        if self.enabled:
            try:
                stored.parent.mkdir(parents=True, exist_ok=True)
                tmp = stored.with_name(stored.name + f".{threading.get_ident()}.part")
                _place(dst, tmp)
                os.replace(tmp, stored)
            except OSError as exc:
                log.debug("Render cache write failed for %s: %s", dst.name, exc)
        return False


def _place(src: Path, dst: Path) -> None:
    """Hard-link when possible (same disk, instant, no extra space), else copy."""
    dst.unlink(missing_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)

"""Gradual transitions (dissolves and fades through black) for the adaptive scene detector. NumPy only.

A fade has no single frame that jumps, so the hard-cut test never sees it. Instead this watches for a short
run of frames that all change a little more than the footage was changing just before (twin comparison:
a low per-frame bar, then a high bar on the total change across the run), and then checks the run really is
a fade rather than a camera move:

* a dissolve: the middle frame is a mix of the frames either side of the run;
* a fade through black: the picture dips to (near) black between two different pictures;
* a fade out to black: the run ends on black (the cut goes at the first black frame; a fade in from black
  never cuts, so the black and the fade in stay with the new scene).

All bars come from the detector's Sensitivity: off below FADES_FROM, catching quicker and bolder fades at 3
and most fades (and some swift camera moves) from 5 up.
"""

from __future__ import annotations

from collections import deque

import numpy as np

FADES_FROM = 2.5    # sensitivity at which fades start to count
MIN_FRAMES = 3      # a run this short is a hard cut (or a flash), the other test's business
BLACK = 16.0        # mean brightness (0..255) at or under which a frame counts as black


class FadeFinder:
    """Feed frames in order with push(); read the cut times from `cuts` after finish().

    With `judge_fades` off it only records `runs`, so the detector can still tell that a "hard cut" at the
    edge of a dissolve is no cut at all.
    """

    def __init__(self, sensitivity: float, judge_fades: bool = True) -> None:
        s = max(float(sensitivity), 1e-3)
        self.judge_fades = judge_fades
        #: (first frame, last frame, median score) of every gradual run of at least MIN_FRAMES
        self.runs: list[tuple[int, int, float]] = []
        self.max_len = 0.25 * s + 0.25          # seconds: longer runs are camera moves, not fades
        self.min_total = 120.0 / s              # mean RGB change (0..255) across the whole run
        self.low_k = 1.0 + 4.5 / s              # a frame is "in the run" at this many times the recent level
        self.low_abs = 3.0 / s                  # ... and at least this score
        self.blend_tol = 0.07 * s               # how far the middle frame may be from a pure mix
        self.cuts: list[float] = []
        self._frames: deque[tuple[float, np.ndarray, float]] = deque()   # (time, small RGB, score)
        self._quiet: deque[float] = deque(maxlen=15)                      # recent scores outside any run
        self._run: list[int] = []        # buffer offsets of the run's frames, relative to _base
        self._base = 0                   # frame number of _frames[0]
        self._n = 0                      # frames pushed
        self._gap = 0
        self._long = False
        self._max_frames: int | None = None

    def push(self, t: float, rgb: np.ndarray, score: float, step: float | None) -> None:
        if self._max_frames is None and step:
            self._max_frames = max(MIN_FRAMES, int(round(self.max_len / step)))
        small = rgb[::4, ::4].astype(np.float32)
        self._frames.append((t, small, score))
        i = self._n
        self._n += 1
        base = float(np.median(self._quiet)) if self._quiet else 0.0
        elevated = len(self._quiet) >= 5 and score > max(self.low_k * base, self.low_abs)
        if elevated:
            if not self._run:
                self._run = [i]
            else:
                self._run.append(i)
            self._gap = 0
            length = self._run[-1] - self._run[0] + 1
            if self._max_frames and length > self._max_frames:
                self._long = True                  # too long for a fade (still a gradual run, though)
            if self._max_frames and length > 3 * self._max_frames:
                # Not a transition at all: the footage simply got busier. That is the new normal.
                self._record(self._run)
                self._quiet.extend(self._frame(k)[2] for k in self._run if k >= self._base)
                self._run, self._gap, self._long = [], 0, False
        else:
            self._quiet.append(score)
            if self._run:
                self._gap += 1
                if self._gap > 1:
                    self._close()
        self._trim()

    def finish(self) -> None:
        if self._run:
            self._close()

    # ------------------------------------------------------------------ internals
    def _frame(self, i: int) -> tuple[float, np.ndarray, float]:
        return self._frames[i - self._base]

    def _record(self, run: list[int]) -> None:
        scores = [self._frame(k)[2] for k in run if k >= self._base] or [0.0]
        self.runs.append((run[0], run[-1], float(np.median(scores))))

    def is_gradual(self, k: int, score: float) -> bool:
        """True if frame k sits in (or just after) a gradual run and stands out little from it: a dissolve's edge."""
        return any(first <= k <= last + 3 and score < 2.0 * med for first, last, med in self.runs)

    def _trim(self) -> None:
        keep_from = (self._run[0] - 1) if self._run else self._n - 2
        limit = (self._max_frames or 300) + 4
        while self._frames and (self._base < keep_from or len(self._frames) > limit + 4):
            if self._run and self._base >= self._run[0] - 1:
                break
            self._frames.popleft()
            self._base += 1

    def _close(self) -> None:
        run, long = self._run, self._long
        self._run, self._gap, self._long = [], 0, False
        a, b = run[0] - 1, run[-1]
        if len(run) < MIN_FRAMES:
            return
        self._record(run)
        if long or not self.judge_fades or a < self._base:
            return
        cut = self.judge([self._frame(k) for k in range(a, b + 1)])
        if cut is not None:
            self.cuts.append(cut)

    def judge(self, frames: list[tuple[float, np.ndarray, float]]) -> float | None:
        """Where to cut a run (first frame = the last one before it), or None if it isn't a fade."""
        first, last = frames[0][1], frames[-1][1]
        bright = [float(f.mean()) for _, f, _ in frames]
        if bright[0] <= BLACK:
            return None                                   # fade in from black: stays with its scene
        if bright[-1] <= BLACK:
            return frames[-1][0]                          # fade out to black: cut where the black begins
        if float(np.abs(first - last).mean()) < self.min_total:
            return None
        dark = int(np.argmin(bright))
        if bright[dark] <= BLACK and 0 < dark < len(frames) - 1:
            return frames[dark][0]                        # dipped through black between two pictures
        mid = len(frames) // 2
        d = last - first
        dd = float((d * d).sum())
        if dd <= 0:
            return None
        w = float(np.clip(((frames[mid][1] - first) * d).sum() / dd, 0.0, 1.0))
        err = float(np.abs(frames[mid][1] - (first + w * d)).mean()) / float(np.abs(d).mean())
        if err > self.blend_tol:
            return None                                   # the middle isn't a mix: something moved
        # Cut where the mix passes half way.
        for t, f, _ in frames[1:]:
            if float(((f - first) * d).sum() / dd) >= 0.5:
                return t
        return frames[mid][0]

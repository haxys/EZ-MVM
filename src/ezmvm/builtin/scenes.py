"""Built-in scene (hard cut) detectors, NumPy only.

Why not "percent of pixels changed"? A fixed threshold on raw pixel change fires all through fast pans and
camera shake, and on every flash or strobe. These detectors instead:

* score each frame on two things: how far the picture moved in a small HSV copy (catches cuts between
  shots with the same colors), and how much its color histogram changed (ignores motion within a shot);
* call a cut only when that score jumps well above the frames on either side (an adaptive threshold), so a
  steady pan, whose every frame scores high, never triggers;
* cancel a cut when the picture comes back to where it was within a fraction of a second (a flash);
* enforce a minimum scene length, so nothing yields micro-clips.

Gradual fades and dissolves have no single frame that jumps. At Sensitivity 2.5 and up the adaptive
detector also looks for them (see fades.py); below that they stay inside one scene.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

import numpy as np

from ezmvm.plugins import Registry, SceneDetector

from .fades import FADES_FROM, FadeFinder

HIST_BINS = (16, 4, 4)  # hue, saturation, value


def rgb_to_hsv(rgb: np.ndarray) -> np.ndarray:
    """uint8 RGB (H, W, 3) -> float32 HSV, every channel scaled to 0..255."""
    f = rgb.astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    v = f.max(axis=-1)
    c = v - f.min(axis=-1)
    s = np.where(v > 0, c / np.maximum(v, 1e-6) * 255.0, 0.0)
    safe = np.maximum(c, 1e-6)
    h = np.where(v == r, (g - b) / safe, np.where(v == g, 2.0 + (b - r) / safe, 4.0 + (r - g) / safe))
    h = np.where(c > 0, (h / 6.0) % 1.0 * 255.0, 0.0)
    return np.stack([h, s, v], axis=-1).astype(np.float32)


class Features:
    __slots__ = ("hist", "hsv")

    def __init__(self, rgb: np.ndarray) -> None:
        self.hsv = rgb_to_hsv(rgb)
        idx = [np.minimum((self.hsv[..., i] * (n / 256.0)).astype(np.int32), n - 1) for i, n in enumerate(HIST_BINS)]
        flat = (idx[0] * HIST_BINS[1] + idx[1]) * HIST_BINS[2] + idx[2]
        hist = np.bincount(flat.ravel(), minlength=int(np.prod(HIST_BINS))).astype(np.float32)
        self.hist = hist / max(1.0, hist.sum())


def pixel_delta(a: Features, b: Features) -> float:
    """Mean per-pixel HSV change on a 0..255 scale. Hue is circular, and counts less in grey areas."""
    d = np.abs(a.hsv - b.hsv)
    dh = np.minimum(d[..., 0], 255.0 - d[..., 0]) * 2.0  # 0..255 after wrap-around
    sat = np.minimum(a.hsv[..., 1], b.hsv[..., 1]) / 255.0  # hue of a grey pixel is noise
    return float(((dh * sat).mean() + d[..., 1].mean() + d[..., 2].mean()) / 3.0)


def hist_delta(a: Features, b: Features) -> float:
    """Histogram change on a 0..255 scale (0.5 * L1 distance, which is 0..1, times 255)."""
    return float(np.abs(a.hist - b.hist).sum() * 0.5 * 255.0)


def frame_delta(a: Features, b: Features) -> float:
    return 0.5 * (pixel_delta(a, b) + hist_delta(a, b))


#: Sensitivity runs 0.5 (only cuts where most of the picture changes) to 10 (fires all the time); higher finds
#: more cuts. It sets both how far a frame must stand out from its neighbours and the smallest change that counts.
DEFAULT_SENSITIVITY = 2.0
SENSITIVITY_RANGE = (0.5, 10.0)


def sensitivity_to_threshold(sensitivity: float) -> float:
    """How many times above its neighbours a change must be: 9 at 0.5, 5 at 1, 3 at 2, 1.8 at 5, 1.4 at 10."""
    return 1.0 + 2.0 * DEFAULT_SENSITIVITY / max(float(sensitivity), 1e-3)


def sensitivity_to_min_score(sensitivity: float) -> float:
    """Smallest change (0..255) that can be a cut: 16 at 0.5, 4 at 2 (a cut to a 5% zoom scores ~10)."""
    return 8.0 / max(float(sensitivity), 1e-3)


class AdaptiveSceneDetector(SceneDetector):
    name = "adaptive"
    description = ("Hard cuts: HSV + color-histogram change vs. neighbouring frames; ignores pans and flashes. "
                   "From sensitivity 2.5 also dissolves and fades")

    def __init__(self, threshold: float | None = None, min_score: float | None = None, min_length: float = 0.6,
                 window: int = 2, flash_window: float = 0.35, sensitivity: float = DEFAULT_SENSITIVITY,
                 **options) -> None:
        if threshold is None:   # a raw threshold wins over sensitivity, for scripts that set it directly
            threshold = sensitivity_to_threshold(sensitivity)
        if min_score is None:
            min_score = sensitivity_to_min_score(sensitivity)
        super().__init__(threshold=threshold, min_score=min_score, min_length=min_length, window=window,
                         flash_window=flash_window, **options)
        self.threshold = float(threshold)      # how many times above its neighbours a frame's score must be
        self.min_score = float(min_score)      # and the smallest absolute score (0..255) that can be a cut
        self.min_length = float(min_length)    # seconds; shorter scenes are merged into the next one
        self.window = max(1, int(window))      # neighbouring frames on each side used as the baseline
        self.flash_window = float(flash_window)
        self.fades = float(sensitivity) >= FADES_FROM     # also split at dissolves and fades
        self.use_runs = True                               # watch gradual runs (False: plain per-frame test)
        self.sensitivity = float(sensitivity)

    # ------------------------------------------------------------------ scoring
    def is_cut(self, scores: list[float], c: int) -> bool:
        s = scores[c]
        if c < 1 or s < self.min_score:
            return False
        lo, hi = max(1, c - self.window), min(len(scores), c + self.window + 1)
        neighbours = [scores[j] for j in range(lo, hi) if j != c]
        base = float(np.mean(neighbours)) if neighbours else 0.0
        return s >= self.threshold * max(base, 1.0)

    def detect(self, frames: Iterable[tuple[float, np.ndarray]], duration: float | None = None) -> list[float]:
        times: list[float] = []
        scores: list[float] = []
        buf: deque[tuple[int, Features]] = deque()  # recent frames, for the flash check
        pending: list[int] = []                    # candidate cut frames awaiting the flash check
        flash_frames = None
        suppress_until = -1
        cuts: list[int] = []

        def settle(c: int, newest: int) -> bool | None:
            """True/False once candidate c is decided, None while frames are still needed."""
            nonlocal suppress_until
            if c <= suppress_until:
                return False
            if self.flash_window <= 0:
                return True
            frames_by_idx = dict(buf)
            pre = frames_by_idx.get(c - 1)
            if pre is None:
                return True
            assert flash_frames is not None  # set before any candidate is settled
            limit = scores[c] / self.threshold
            for j in range(c + 1, min(newest, c + flash_frames) + 1):
                if j in frames_by_idx and frame_delta(pre, frames_by_idx[j]) < limit:
                    suppress_until = j   # the cut back out of the flash is not a scene either
                    return False
            return True if newest >= c + flash_frames else None

        next_c = 1  # first frame whose cut test has not run yet

        def process(newest: int, final: bool = False) -> None:
            nonlocal next_c
            last = newest if final else newest - self.window  # tests need `window` frames after c
            for c in range(next_c, last + 1):
                if self.is_cut(scores, c):
                    pending.append(c)
            next_c = max(next_c, last + 1)
            for k in list(pending):
                verdict = settle(k, newest)
                if verdict is None and final:
                    verdict = True
                if verdict is not None:
                    pending.remove(k)
                    if verdict:
                        cuts.append(k)

        prev: Features | None = None
        fades = FadeFinder(self.sensitivity, judge_fades=self.fades) if self.use_runs else None
        step: float | None = None
        i = -1
        for i, (t, rgb) in enumerate(frames):
            feat = Features(rgb)
            times.append(float(t))
            scores.append(frame_delta(prev, feat) if prev is not None else 0.0)
            if step is None and len(times) >= 8:
                step = float(np.median(np.diff(times))) or 1 / 30
            if fades is not None:
                fades.push(float(t), rgb, scores[-1], step)
            prev = feat
            buf.append((i, feat))
            if flash_frames is None and len(times) >= 8:
                step = float(np.median(np.diff(times))) or 1 / 30
                flash_frames = max(1, int(round(self.flash_window / step)))
            if flash_frames is None:
                continue
            while len(buf) > flash_frames + self.window + 2:
                buf.popleft()
            process(i)
        if i < 0:
            return []
        if flash_frames is None:  # under 8 frames: too short to measure the frame rate, skip the flash check
            flash_frames = 1
            self.flash_window, saved = 0.0, self.flash_window
            try:
                process(i, final=True)
            finally:
                self.flash_window = saved
        else:
            process(i, final=True)
        if fades is None:
            found = [times[k] for k in sorted(set(cuts))]
        else:
            fades.finish()   # a "hard cut" on the edge of a dissolve is the dissolve's business
            found = sorted({times[k] for k in set(cuts) if not fades.is_gradual(k, scores[k])} | set(fades.cuts))
        return self._enforce_length(found, times, duration)

    def _enforce_length(self, cut_times: list[float], times: list[float], duration: float | None) -> list[float]:
        end = duration if duration else (times[-1] + (times[-1] - times[-2] if len(times) > 1 else 0.0))
        kept: list[float] = []
        last = 0.0
        for t in cut_times:
            if t - last >= self.min_length:
                kept.append(t)
                last = t
        if kept and end - kept[-1] < self.min_length:
            kept.pop()  # a too-short final scene joins the one before it
        return kept


class ThresholdSceneDetector(AdaptiveSceneDetector):
    """The simple approach, kept for comparison: a cut wherever the score passes a fixed value."""

    name = "threshold"
    description = "Hard cuts wherever frame change passes a fixed score (simple; misfires on fast motion)"

    def __init__(self, min_score: float = 30.0, min_length: float = 0.6, **options) -> None:
        options.pop("threshold", None)  # no adaptive ratio here
        options.pop("sensitivity", None)
        options.pop("flash_window", None)
        super().__init__(threshold=1.0, min_score=min_score, min_length=min_length, flash_window=0.0, **options)
        self.fades = self.use_runs = False

    def is_cut(self, scores: list[float], c: int) -> bool:
        return c >= 1 and scores[c] >= self.min_score


def register(reg: Registry) -> None:
    reg.register(AdaptiveSceneDetector)
    reg.register(ThresholdSceneDetector)

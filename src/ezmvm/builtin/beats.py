"""Built-in beat detectors.

`spectral` is a dependency-light tracker written with NumPy only (spectral-flux onsets,
autocorrelation tempo estimate, and Ellis-style dynamic-programming beat tracking). It avoids
librosa's numba/llvmlite stack, which is the heaviest and most fragile part of a typical install.
"""

from __future__ import annotations

import numpy as np

from ezmvm.plugins import BeatDetector, Registry


def onset_envelope(y: np.ndarray, sr: int, n_fft: int = 2048, hop: int = 512) -> np.ndarray:
    """Spectral-flux onset strength, one value per hop."""
    if len(y) < n_fft:
        y = np.pad(y, (0, n_fft - len(y)))
    y = np.pad(y, (n_fft // 2, n_fft // 2))
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop]
    window = np.hanning(n_fft).astype(np.float32)
    flux = np.zeros(len(frames), dtype=np.float64)
    prev = None
    for i in range(0, len(frames), 512):  # chunked to keep memory flat on long songs
        mag = np.abs(np.fft.rfft(frames[i:i + 512] * window, axis=1))
        logmag = np.log1p(1000.0 * mag)
        if prev is not None:
            logmag_all = np.vstack([prev, logmag])
        else:
            logmag_all = np.vstack([logmag[:1], logmag])
        diff = np.maximum(0.0, np.diff(logmag_all, axis=0)).mean(axis=1)
        flux[i:i + len(diff)] = diff
        prev = logmag[-1:]
    # Remove slow trends so quiet and loud sections are treated alike.
    win = max(1, int(round(sr / hop)))  # ~1 second
    trend = np.convolve(flux, np.ones(win) / win, mode="same")
    flux = np.maximum(0.0, flux - trend)
    std = flux.std()
    return flux / std if std > 0 else flux


def estimate_period(onset: np.ndarray, fps: float, bpm_min: float = 60, bpm_max: float = 200,
                    prior_bpm: float = 120.0) -> float:
    """Beat period in frames, from a tempo-weighted autocorrelation of the onset envelope."""
    x = onset - onset.mean()
    n = len(x)
    size = 1 << (2 * n - 1).bit_length()
    spec = np.fft.rfft(x, size)
    ac = np.fft.irfft(spec * np.conj(spec), size)[:n]
    lo = max(1, int(fps * 60 / bpm_max))
    hi = min(n - 1, int(np.ceil(fps * 60 / bpm_min)))
    if hi <= lo:
        return fps * 60 / prior_bpm
    lags = np.arange(lo, hi + 1)
    bpms = 60.0 * fps / lags
    weight = np.exp(-0.5 * (np.log2(bpms / prior_bpm) / 0.9) ** 2)
    score = ac[lags] * weight
    k = int(np.argmax(score))
    lag = float(lags[k])
    if 0 < k < len(score) - 1:  # parabolic refinement for sub-frame precision
        a, b, c = score[k - 1], score[k], score[k + 1]
        denom = a - 2 * b + c
        if denom != 0:
            lag += 0.5 * (a - c) / denom
    return lag


def track_beats(onset: np.ndarray, period: float, tightness: float = 100.0) -> np.ndarray:
    """Dynamic-programming beat tracker (Ellis 2007). Returns beat frame indices."""
    n = len(onset)
    if n == 0:
        return np.array([], dtype=int)
    half = int(round(period))
    k = np.arange(-half, half + 1)
    local = np.convolve(onset, np.exp(-0.5 * (k * 32.0 / period) ** 2), mode="same")
    window = np.arange(-int(round(2 * period)), -int(round(period / 2)) + 1)
    penalty = -tightness * np.log(-window / period) ** 2
    cum = local.copy()
    back = np.full(n, -1, dtype=int)
    for i in range(n):
        z = i + window
        valid = z >= 0
        if not valid.any():
            continue
        cand = cum[z[valid]] + penalty[valid]
        j = int(np.argmax(cand))
        if cand[j] > 0:
            cum[i] = local[i] + cand[j]
            back[i] = z[valid][j]
    # Start from the strongest peak near the end, then follow back-links.
    peaks = np.flatnonzero((cum[1:-1] > cum[:-2]) & (cum[1:-1] >= cum[2:])) + 1
    if len(peaks) == 0:
        return np.array([int(np.argmax(cum))])
    threshold = 0.5 * np.median(cum[peaks])
    good = peaks[cum[peaks] >= threshold]
    i = int(good[-1]) if len(good) else int(peaks[-1])
    found: list[int] = []
    while i >= 0:
        found.append(i)
        i = back[i]
    beats = np.array(found[::-1])
    # Trim weak beats at the edges (silence/fades).
    strength = local[beats]
    keep = strength >= 0.25 * np.sqrt(np.mean(local ** 2))
    if keep.any():
        first, last = np.flatnonzero(keep)[[0, -1]]
        beats = beats[first:last + 1]
    return beats


class SpectralBeatDetector(BeatDetector):
    """Options: bpm_min, bpm_max, prior_bpm (tempo to prefer when ambiguous), tightness."""

    name = "spectral"
    description = "Built-in NumPy beat tracker (no extra installs)."

    def detect(self, samples, sr):
        hop = 512
        onset = onset_envelope(samples, sr, hop=hop)
        fps = sr / hop
        period = estimate_period(onset, fps,
                                 bpm_min=float(self.options.get("bpm_min", 60)),
                                 bpm_max=float(self.options.get("bpm_max", 200)),
                                 prior_bpm=float(self.options.get("prior_bpm", 120)))
        frames = track_beats(onset, period, tightness=float(self.options.get("tightness", 100)))
        # Each onset frame is centred on its time (frames were padded by n_fft/2).
        return frames * hop / sr


class FixedTempoDetector(BeatDetector):
    """Options: bpm (required), first_beat (seconds). Use when you already know the tempo."""

    name = "fixed"
    description = "Fixed tempo grid: set bpm and first_beat yourself."

    def detect(self, samples, sr):
        bpm = float(self.options.get("bpm", 0))
        if bpm <= 0:
            raise ValueError("The 'fixed' beat detector needs beats.options.bpm, e.g. bpm = 128")
        first = float(self.options.get("first_beat", 0.0))
        return np.arange(first, len(samples) / sr, 60.0 / bpm)


class LibrosaBeatDetector(BeatDetector):
    name = "librosa"
    description = "librosa's beat tracker (optional: install with the 'librosa' extra)."

    def detect(self, samples, sr):
        try:
            import librosa
        except ImportError:
            raise RuntimeError("librosa is not installed. Run: uv sync --extra librosa") from None
        _, frames = librosa.beat.beat_track(y=samples, sr=sr, units="frames")
        return librosa.frames_to_time(frames, sr=sr)


def register(registry: Registry) -> None:
    for cls in (SpectralBeatDetector, FixedTempoDetector, LibrosaBeatDetector):
        registry.register(cls)

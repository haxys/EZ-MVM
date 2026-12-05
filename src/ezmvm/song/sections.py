"""Suggest the sections of a song from how it sounds: where the music changes, which parts repeat, how hard
each part hits.

Pure NumPy, and pure: samples and beat times in, suggestions out. The steps:

1. **Measure each bar.** On the beat grid (bars counted from the downbeat that fits the music best), average
   per bar: loudness, brightness (spectral centroid), how busy it is (onset strength), its timbre (energy
   in log-spaced bands) and which notes play (chroma).
2. **Find the boundaries.** Compare every bar with every other bar (a self-similarity matrix) and slide a
   checkerboard kernel down its diagonal: the novelty curve peaks where the music stops resembling what came
   before. Boundaries snap to 4- or 8-bar phrases.
3. **Group and label.** Sections that sound alike share a letter (A, B, A, B, C); each also gets an energy
   level, low, mid or high, relative to the rest of the song.

Labels are letters, not "verse" or "chorus": repetition and energy can be measured, song-part names can only
be guessed. Section presets key on exactly these two (see `SuggestedSection.group` and `.energy`).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..choreography import ENERGY_LEVELS
PHRASES = (4, 8)            # bars a boundary can snap to
LEAD_IN = "Lead-in"         # the beats before the first downbeat, when the song starts on a pickup

_N_FFT = 2048
_HOP = 512
_BANDS = 12                 # timbre bands, log-spaced between _F_LO and _F_HI
_F_LO, _F_HI = 60.0, 8000.0


@dataclass
class SuggestedSection:
    """One suggested section: where it is, which repeat group it belongs to, and how much energy it has."""

    start: float              # seconds from the start of the audio window
    end: float
    first_bar: int            # index of its first bar (0 = the first full bar of the song)
    bars: int
    group: str | None         # "A", "B"...: sections that sound alike share a letter (None: the lead-in)
    energy: str               # "low", "mid" or "high", relative to the rest of the song
    energy_score: float       # 0..1 across this song's sections (0 = calmest, 1 = most intense)
    repeat: int = 1           # 1 for the first A, 2 for the second A...

    @property
    def name(self) -> str:
        """'A1 · high'; a lead-in is just 'Lead-in'."""
        if self.group is None:
            return LEAD_IN
        return f"{self.group}{self.repeat} · {self.energy}"


@dataclass
class SectionOptions:
    phrase: int = 4               # boundaries land every this many bars (4 or 8), counted from the best-fitting bar
    min_bars: int = 8             # shortest section, in bars
    sensitivity: float = 0.5      # 0..1: higher finds more boundaries
    similarity: float = 0.75      # 0..1: how alike two sections must sound to share a letter

    def check(self) -> None:
        if self.phrase not in PHRASES:
            raise ValueError(f"Phrase length must be one of {', '.join(map(str, PHRASES))} bars")
        if self.min_bars < 1:
            raise ValueError("Sections need at least one bar")
        if not 0 <= self.sensitivity <= 1 or not 0 <= self.similarity <= 1:
            raise ValueError("Sensitivity and similarity go from 0 to 1")


@dataclass
class BarFeatures:
    """Per-bar measurements. Rows are bars."""

    starts: np.ndarray        # bar start times (seconds)
    ends: np.ndarray
    loudness: np.ndarray      # dB
    brightness: np.ndarray    # spectral centroid, Hz
    busyness: np.ndarray      # mean onset strength
    timbre: np.ndarray        # (bars, _BANDS) log band energies
    chroma: np.ndarray        # (bars, 12) pitch-class profile, sums to 1
    phase: int                # index of the beat the first bar starts on


# ------------------------------------------------------------------ 1. measure
def _frames(samples: np.ndarray, sr: int):
    """Per STFT frame: frame times, power spectra (chunked), frequencies."""
    y = np.asarray(samples, dtype=np.float32)
    if len(y) < _N_FFT:
        y = np.pad(y, (0, _N_FFT - len(y)))
    y = np.pad(y, (_N_FFT // 2, _N_FFT // 2))
    frames = np.lib.stride_tricks.sliding_window_view(y, _N_FFT)[::_HOP]
    window = np.hanning(_N_FFT).astype(np.float32)
    freqs = np.fft.rfftfreq(_N_FFT, 1 / sr)
    times = np.arange(len(frames)) * _HOP / sr
    return times, frames, window, freqs


def _frame_features(samples: np.ndarray, sr: int):
    times, frames, window, freqs = _frames(samples, sr)
    n = len(frames)
    edges = np.geomspace(_F_LO, min(_F_HI, sr / 2 * 0.95), _BANDS + 1)
    band_of = np.digitize(freqs, edges) - 1                       # -1 / _BANDS: outside
    pitched = (freqs >= 55) & (freqs <= 5000)
    pc = np.zeros(len(freqs), dtype=int)
    pc[pitched] = (np.round(12 * np.log2(freqs[pitched] / 440.0)).astype(int) + 9) % 12  # C = 0
    low = freqs < 200

    loud = np.empty(n)
    cent = np.empty(n)
    flux = np.zeros(n)
    kick = np.zeros(n)
    bands = np.zeros((n, _BANDS))
    chroma = np.zeros((n, 12))
    prev = None
    for i in range(0, n, 512):  # chunked, like the beat tracker, to keep memory flat on long songs
        mag = np.abs(np.fft.rfft(frames[i:i + 512] * window, axis=1)).astype(np.float64)
        power = mag ** 2
        total = power.sum(axis=1)
        k = len(mag)
        loud[i:i + k] = 10 * np.log10(total + 1e-10)
        cent[i:i + k] = (mag * freqs).sum(axis=1) / (mag.sum(axis=1) + 1e-10)
        for b in range(_BANDS):
            bands[i:i + k, b] = np.log10(power[:, band_of == b].sum(axis=1) + 1e-10)
        for p in range(12):
            chroma[i:i + k, p] = power[:, pitched & (pc == p)].sum(axis=1)
        logmag = np.log1p(1000.0 * mag)
        both = np.vstack([prev if prev is not None else logmag[:1], logmag])
        rise = np.maximum(0.0, np.diff(both, axis=0))
        flux[i:i + k] = rise.mean(axis=1)
        kick[i:i + k] = rise[:, low].mean(axis=1)
        prev = logmag[-1:]
    return times, loud, cent, flux, kick, bands, chroma


def downbeat_phase(beats: np.ndarray, frame_times: np.ndarray, kick: np.ndarray, chroma: np.ndarray,
                   beats_per_bar: int) -> int:
    """Which beat (0..beats_per_bar-1) is the first downbeat: the phase where low-end hits and chord changes
    land most strongly, since both tend to fall on the one."""
    if beats_per_bar <= 1 or len(beats) < 2 * beats_per_bar:
        return 0
    idx = np.clip(np.searchsorted(frame_times, beats), 0, len(frame_times) - 1)
    # Strength at each beat: the strongest low-end onset within ~50 ms.
    hits = np.array([kick[max(0, j - 2): j + 3].max() for j in idx])
    # Harmonic change at each beat: chroma just before vs just after.
    norm = chroma / (chroma.sum(axis=1, keepdims=True) + 1e-10)
    span = max(1, int(np.median(np.diff(idx)) // 2)) if len(idx) > 1 else 4
    change = np.array([np.abs(norm[j:j + span].mean(axis=0) - norm[max(0, j - span):j].mean(axis=0)).sum()
                       if j - span >= 0 and j + span <= len(norm) else 0.0 for j in idx])

    def z(x):
        s = x.std()
        return (x - x.mean()) / s if s > 0 else x * 0
    score = z(hits) + z(change)
    return int(np.argmax([score[p::beats_per_bar].mean() for p in range(beats_per_bar)]))


def bar_features(samples: np.ndarray, sr: int, beats: np.ndarray, beats_per_bar: int = 4) -> BarFeatures:
    """Measure every whole bar of the song (bars start on the downbeat `downbeat_phase` picks)."""
    beats = np.asarray(beats, dtype=float)
    times, loud, cent, flux, kick, bands, chroma = _frame_features(samples, sr)
    bpb = max(1, beats_per_bar)
    phase = downbeat_phase(beats, times, kick, chroma, bpb)
    downs = beats[phase::bpb]
    if len(downs) < 2:
        raise ValueError("The song is too short to find sections in (fewer than two bars)")
    period = float(np.median(np.diff(beats))) if len(beats) > 1 else 0.5
    duration = len(samples) / sr
    starts = downs
    ends = np.append(downs[1:], min(duration, downs[-1] + bpb * period))
    keep = ends - starts > 0.5 * bpb * period    # drop a last bar the song ends partway through
    starts, ends = starts[keep], ends[keep]
    n = len(starts)
    lo = np.searchsorted(times, starts)
    hi = np.maximum(lo + 1, np.searchsorted(times, ends))

    def per_bar(x):
        return np.array([x[a:b].mean(axis=0) for a, b in zip(lo, hi)]).reshape(n, *x.shape[1:])
    ch = per_bar(chroma)
    ch = ch / (ch.sum(axis=1, keepdims=True) + 1e-10)
    return BarFeatures(starts, ends, per_bar(loud), per_bar(cent), per_bar(flux), per_bar(bands), ch, phase)


# ------------------------------------------------------------------ 2. boundaries
def _zscore(x: np.ndarray) -> np.ndarray:
    x = x.reshape(len(x), -1)
    s = x.std(axis=0)
    return (x - x.mean(axis=0)) / np.where(s > 1e-9, s, 1.0)


def feature_matrix(f: BarFeatures) -> np.ndarray:
    """One row per bar: timbre, harmony and dynamics, each standardised and weighted equally."""
    groups = [_zscore(f.timbre), _zscore(f.chroma),
              _zscore(np.column_stack([f.loudness, np.log(f.brightness + 1), f.busyness]))]
    return np.hstack([g / np.sqrt(g.shape[1]) for g in groups])


def self_similarity(x: np.ndarray) -> np.ndarray:
    """Bars x bars similarity, 1 on the diagonal, toward 0 for bars that sound nothing alike."""
    sq = (x ** 2).sum(axis=1)
    d2 = np.maximum(0.0, sq[:, None] + sq[None, :] - 2 * x @ x.T)
    off = d2[~np.eye(len(x), dtype=bool)]
    scale = float(np.median(off)) if off.size and np.median(off) > 0 else 1.0
    return np.exp(-d2 / scale)


def novelty(ssm: np.ndarray, half: int = 4) -> np.ndarray:
    """Novelty at each bar line i (between bar i-1 and bar i): a Gaussian-tapered checkerboard kernel of
    `half` bars each side, run down the diagonal. 0 at the edges; normalised so the peak is 1."""
    n = len(ssm)
    half = max(1, min(half, n // 2))
    k = np.arange(-half, half) + 0.5
    taper = np.exp(-0.5 * (k / (0.6 * half)) ** 2)
    sign = np.sign(k)
    kernel = np.outer(sign, sign) * np.outer(taper, taper)   # + within a side, - across the line
    padded = np.pad(ssm, half, mode="reflect") if n > half else np.pad(ssm, half, mode="edge")
    out = np.zeros(n + 1)
    for i in range(1, n):
        block = padded[i: i + 2 * half, i: i + 2 * half]
        out[i] = (kernel * block).sum()
    out = np.maximum(out, 0.0)
    peak = float(np.max(out))
    return out / peak if peak > 0 else out


def phrase_origin(nov: np.ndarray, phrase: int) -> int:
    """The bar (0..phrase-1) phrases count from: the offset whose bar lines carry the most novelty."""
    n = len(nov) - 1
    if n <= phrase:
        return 0
    return int(np.argmax([nov[o:n:phrase].sum() if o else nov[phrase:n:phrase].sum() for o in range(phrase)]))


def pick_boundaries(nov: np.ndarray, phrase: int, min_bars: int, sensitivity: float) -> list[int]:
    """Bar lines (1..bars-1) to start a section at: novelty peaks on the phrase grid, strongest first, never
    closer than `min_bars` to each other or to either end of the song."""
    n = len(nov) - 1
    origin = phrase_origin(nov, phrase)
    grid = [g for g in range(origin, n, phrase) if g > 0]
    if not grid:
        return []
    # A grid line's score: the strongest novelty within a bar of it (fills and pickups blur the exact bar).
    score = {g: float(nov[max(1, g - 1): g + 2].max()) for g in grid}
    # How high counts as a peak, against the curve's typical level (its median over every bar line).
    med = float(np.median(nov[1:n])) if n > 1 else 0.0
    threshold = med + (1.0 - sensitivity) * (float(nov.max()) - med) * 0.5
    threshold = max(threshold, 0.15)
    chosen: list[int] = []
    for g in sorted(grid, key=lambda g: -score[g]):
        if score[g] < threshold:
            break
        if g < min_bars or n - g < min_bars or any(abs(g - c) < min_bars for c in chosen):
            continue
        chosen.append(g)
    return sorted(chosen)


# ------------------------------------------------------------------ 3. labels
def group_letters(ssm: np.ndarray, spans: list[tuple[int, int]], similarity: float) -> list[str]:
    """A letter per section; sections whose bars resemble each other (block-mean similarity, relative to
    how alike each section is with itself) share one. Letters go A, B, C... in order of first appearance."""
    def block(a, b):
        return float(ssm[a[0]:a[1], b[0]:b[1]].mean())
    selfsim = [block(s, s) for s in spans]
    groups: list[list[int]] = []
    letters: list[str] = []
    for i, s in enumerate(spans):
        best, best_sim = None, similarity
        for g, members in enumerate(groups):
            sim = np.mean([block(s, spans[j]) / np.sqrt(selfsim[i] * selfsim[j]) for j in members])
            if sim >= best_sim:
                best, best_sim = g, sim
        if best is None:
            groups.append([i])
            letters.append(_letter(len(groups) - 1))
        else:
            groups[best].append(i)
            letters.append(_letter(best))
    return letters


def _letter(k: int) -> str:
    """A..Z, then AA, AB..."""
    s = ""
    k += 1
    while k:
        k, r = divmod(k - 1, 26)
        s = chr(65 + r) + s
    return s


def energy_levels(f: BarFeatures, spans: list[tuple[int, int]]) -> tuple[list[str], list[float]]:
    """Each section's energy (loudness, busyness and brightness, in that order of weight), scaled 0..1 across
    the song's sections, and its level. When every section sounds about as intense, they're all "mid"."""
    loud = _zscore(f.loudness)[:, 0]
    busy = _zscore(f.busyness)[:, 0]
    bright = _zscore(np.log(f.brightness + 1))[:, 0]
    per_bar = 0.5 * loud + 0.3 * busy + 0.2 * bright
    raw = np.array([per_bar[a:b].mean() for a, b in spans])
    spread = float(raw.max() - raw.min()) if len(raw) else 0.0
    if len(raw) < 2 or spread < 0.5:   # under half a standard deviation (of bar energy) apart: no real contrast
        return ["mid"] * len(raw), [0.5] * len(raw)
    score = (raw - raw.min()) / spread
    levels = [ENERGY_LEVELS[min(2, int(s * 3))] for s in score]
    return levels, [round(float(s), 3) for s in score]


# ------------------------------------------------------------------ all together
def suggest_sections(samples: np.ndarray, sr: int, beats: np.ndarray, beats_per_bar: int = 4,
                     options: SectionOptions | None = None) -> list[SuggestedSection]:
    """Suggested sections covering the whole audio window, in order. Raises ValueError for a song too short
    (or with too few beats) to have sections."""
    opts = options or SectionOptions()
    opts.check()
    beats = np.sort(np.asarray(beats, dtype=float))
    f = bar_features(samples, sr, beats, beats_per_bar)
    n = len(f.starts)
    duration = len(samples) / sr
    ssm = self_similarity(feature_matrix(f))
    if n < 2 * opts.min_bars:
        lines: list[int] = []
    else:
        nov = novelty(ssm, half=4)  # compare 4 bars either side, whatever the phrase
        lines = pick_boundaries(nov, opts.phrase, opts.min_bars, opts.sensitivity)
    spans = list(zip([0, *lines], [*lines, n]))
    if len(spans) > 1:
        letters = group_letters(ssm, spans, opts.similarity)
    else:
        letters = ["A"]
    levels, scores = energy_levels(f, spans)

    out: list[SuggestedSection] = []
    if f.starts[0] > 0.05 and f.phase > 0:
        # The song starts on a pickup: give the beats before the first downbeat their own little section,
        # so every other section's bars count from a real "one".
        out.append(SuggestedSection(0.0, float(f.starts[0]), -1, 0, None, levels[0], scores[0]))
    seen: dict[str, int] = {}
    for (a, b), letter, level, score in zip(spans, letters, levels, scores):
        seen[letter] = seen.get(letter, 0) + 1
        start = 0.0 if not out and a == 0 else float(f.starts[a])
        end = duration if b == n else float(f.starts[b])
        out.append(SuggestedSection(start, end, a, b - a, letter, level, score, seen[letter]))
    return out

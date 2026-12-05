"""Built-in sequencers: decide which footage fills each slot between cuts."""

from __future__ import annotations

import re
from collections import deque
from pathlib import Path

from ezmvm.plugins import Registry, Sequencer, Shot

# Suffixes EZ-MVM adds when it splits a video: scene detection (`_scene012`), manual cuts (`_a`, `_b`,
# `_part03`) and de-duplicated names (` (2)`). Stripping them repeatedly gives back the source video.
_DERIVED = re.compile(r"(?:_scene\d{3,}|_part\d{2,}|_[a-z]| \(\d+\))$")


def source_of(path: Path) -> str:
    """The video a clip was split from, so clips from one source can be told apart from the rest."""
    stem = path.stem
    while True:
        shorter = _DERIVED.sub("", stem)
        if shorter == stem or not shorter:
            return stem.lower()
        stem = shorter


class SequentialSequencer(Sequencer):
    name = "sequential"
    description = "Play through clips in order, wrapping around when footage runs out."

    def plan(self, clips, lengths, rng):
        shots, ci, pos = [], 0, clips[0].start
        for need in lengths:
            # Move on when the current clip can't supply this shot; give up after one full lap.
            for _ in range(len(clips) + 1):
                if clips[ci].end - pos >= need:
                    break
                ci = (ci + 1) % len(clips)
                pos = clips[ci].start
            # If no clip is long enough, the renderer freezes the last frame to fill the gap.
            shots.append(Shot(clips[ci].path, pos, need))
            pos += need
        return shots


class RandomSequencer(Sequencer):
    name = "random"
    description = "Pick a random clip and a random moment in it for every shot."

    def plan(self, clips, lengths, rng):
        shots, last = [], None
        for need in lengths:
            fitting = [c for c in clips if c.length >= need] or [max(clips, key=lambda c: c.length)]
            pool = [c for c in fitting if c is not last] or fitting  # avoid the same clip twice in a row
            clip = rng.choice(pool)
            start = clip.start + rng.uniform(0, max(0.0, clip.length - need))
            shots.append(Shot(clip.path, start, need))
            last = clip
        return shots


class VariedSequencer(Sequencer):
    name = "varied"
    description = "Spread shots across source videos: no source twice in a row, least-used clips first."
    per_section = True  # each section is planned on its own, so editing one section leaves the others alone

    def __init__(self, recent: int = 3, tries: int = 6):
        self.recent = recent  # how many recent shots' source videos to avoid
        self.tries = tries    # candidate start points per pick when reusing a long clip

    takes_shown = True  # plan() accepts `shown`: stretches already on screen elsewhere, to steer away from

    def plan(self, clips, lengths, rng, shown=None):
        """`shown` maps a clip's path to in-points already shown (e.g. by an earlier repeat of this section):
        those clips count as used, and a reuse starts as far from those points as the clip allows."""
        order = sorted(clips, key=lambda c: (str(c.path), c.start))
        rng.shuffle(order)  # seeded: ties between equally-used clips break the same way every time
        sources = {id(c): source_of(c.path) for c in order}
        uses: dict[int, int] = {}
        source_uses: dict[str, int] = {}
        starts: dict[int, list[float]] = {}
        for c in order:
            seen = [t for t in (shown or {}).get(c.path, []) if c.start <= t < c.end]
            if seen:
                uses[id(c)], starts[id(c)] = len(seen), list(seen)
        recent: deque[str] = deque(maxlen=max(self.recent, 1))
        shots = []
        for need in lengths:
            fitting = [c for c in order if c.length >= need] or [max(order, key=lambda c: c.length)]
            # Never the previous shot's source if anything else fits; then the least-used clip, preferring
            # sources not seen in the last few shots and sources used least overall.
            pool = [c for c in fitting if not recent or sources[id(c)] != recent[-1]] or fitting
            clip = min(pool, key=lambda c: (uses.get(id(c), 0), sources[id(c)] in recent,
                                            source_uses.get(sources[id(c)], 0)))
            start = self._start(clip, need, starts.setdefault(id(clip), []), rng)
            shots.append(Shot(clip.path, start, need))
            uses[id(clip)] = uses.get(id(clip), 0) + 1
            source_uses[sources[id(clip)]] = source_uses.get(sources[id(clip)], 0) + 1
            starts[id(clip)].append(start)
            recent.append(sources[id(clip)])
        return shots

    def _start(self, clip, need, used, rng):
        slack = max(0.0, clip.length - need)
        if not used or slack <= 0:
            return clip.start  # a clip's (scene's) first frame is its cleanest entry point
        # Reusing a clip: take the candidate furthest from the stretches already shown.
        options = [clip.start + rng.uniform(0, slack) for _ in range(self.tries)]
        return max(options, key=lambda s: min(abs(s - u) for u in used))


def register(registry: Registry) -> None:
    registry.register(VariedSequencer)
    registry.register(SequentialSequencer)
    registry.register(RandomSequencer)

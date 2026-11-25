"""Built-in sequencers: decide which footage fills each slot between cuts."""

from __future__ import annotations

from ezmvm.plugins import Registry, Sequencer, Shot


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


def register(registry: Registry) -> None:
    registry.register(SequentialSequencer)
    registry.register(RandomSequencer)

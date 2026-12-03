"""Built-in visual beat detector: finds moments of impact in a clip, to suggest beats the user can accept or edit.

A "visual beat" is where movement stops or reverses abruptly: a foot landing, a punch connecting, a head
snapping round, a ball bouncing. (This follows Davis & Agrawala, "Visual Rhythm and Beat", 2018, which
models visual beats as sharp decelerations of motion.) Plain frame differencing can't see these: a ball
that reverses keeps the same speed, so the amount of change per frame doesn't move. So we estimate a
coarse motion field by block matching on small greyscale frames and score, per frame, how hard the
motion brakes against its previous direction. Flashes and cuts are added as a weaker second cue.

It is a suggestion tool. Dance and fight footage usually gives good candidates; slow, smooth or
handheld footage gives few or noisy ones, which is why marking by hand stays the main way in.
"""

from __future__ import annotations

from typing import Iterable

import numpy as np

from ezmvm.plugins import Registry, VisualBeatDetector

_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


def block_flow(prev: np.ndarray, cur: np.ndarray, block: int = 12, radius: int = 4) -> np.ndarray:
    """Coarse motion field from `prev` to `cur` (greyscale float arrays): one (dx, dy) per block.

    Blocks with too little texture to match reliably get (0, 0).
    """
    H, W = cur.shape
    by, bx = H // block, W // block
    h, w = by * block, bx * block
    cur = cur[:h, :w]
    pad = np.pad(prev[:h, :w], radius, mode="edge")
    shifts = [(dx, dy) for dy in range(-radius, radius + 1) for dx in range(-radius, radius + 1)]
    sad = np.empty((len(shifts), by, bx), dtype=np.float32)
    for n, (dx, dy) in enumerate(shifts):
        # Content that moved by (dx, dy) means cur[y, x] == prev[y - dy, x - dx].
        ref = pad[radius - dy:radius - dy + h, radius - dx:radius - dx + w]
        sad[n] = np.abs(cur - ref).reshape(by, block, bx, block).sum(axis=(1, 3))
    zero = sad[shifts.index((0, 0))]
    best = sad.argmin(axis=0)
    best_sad = np.take_along_axis(sad, best[None], axis=0)[0]
    # Only trust a match that clearly beats "nothing moved" on a block with some texture.
    reliable = (best_sad < 0.8 * zero) & (zero > 2.0 * block * block)
    s = np.array(shifts, dtype=np.float32)
    flow = s[best]  # (by, bx, 2)
    flow[~reliable] = 0
    return flow


def braking(flows: np.ndarray, span: int = 2) -> np.ndarray:
    """Per frame: how sharply motion slows down or reverses against its previous direction.

    flows: (N, by, bx, 2), the motion into each frame. Frame k scores high when blocks moved fast on
    the way into it and much less (or backwards) on the way out: k is the moment of contact.
    """
    n = len(flows)
    out = np.zeros(n, dtype=np.float32)
    for k in range(span, n - span):
        before = flows[k - span + 1:k + 1].mean(axis=0)
        after = flows[k + 1:k + 1 + span].mean(axis=0)
        speed = np.linalg.norm(before, axis=-1)
        moving = speed > 0.75  # pixels per frame at analysis size
        if not moving.any():
            continue
        unit = before[moving] / speed[moving, None]
        drop = -np.sum((after[moving] - before[moving]) * unit, axis=-1)  # velocity lost along old direction
        out[k] = float(np.clip(drop, 0, None).sum() / moving.size)
    return out


class MotionBeats(VisualBeatDetector):
    name = "motion"
    description = "Sudden stops and reversals of movement (impacts), plus flashes. Options: sensitivity, min_gap."
    analysis_size = (96, 54)

    def analyse(self, frames: Iterable[tuple[float, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
        times, flows, change = [], [], []
        prev = None
        for t, rgb in frames:
            g = rgb.astype(np.float32) @ _LUMA
            if prev is None:
                H, W = g.shape
                flows.append(np.zeros((H // 12, W // 12, 2), dtype=np.float32))
                change.append(0.0)
            else:
                flows.append(block_flow(prev, g))
                change.append(float(np.mean(np.abs(g - prev))))
            times.append(t)
            prev = g
        if len(times) < 3:
            return np.array(times, dtype=float), np.zeros(len(times))
        brake = braking(np.stack(flows))
        # Flashes and cuts: a jump in frame-to-frame change well above the frames around it.
        change_arr = np.array(change)
        local = np.array([np.median(change_arr[max(0, k - 4):k + 5]) for k in range(len(change_arr))])
        flash = np.clip(change_arr - 2.0 * local, 0, None)

        def norm(x: np.ndarray) -> np.ndarray:
            top = float(np.percentile(x, 99.5))
            return x / top if top > 1e-6 else x * 0

        return np.array(times, dtype=float), norm(brake) + 0.5 * norm(flash)


def register(registry: Registry) -> None:
    registry.register(MotionBeats)

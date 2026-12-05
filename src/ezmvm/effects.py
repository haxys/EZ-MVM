"""Shot effects in the core: resolving them on the timeline and turning time maps into FFmpeg filters.

Effects are plugins (ezmvm.plugins.Effect). A retiming effect (e.g. speed_ramp) gives each clip slot of a
shot a TimeMap; the renderer plays the footage, and the clip's own sound, by it. A filtering effect (e.g.
pulse) adds a filtergraph fragment to the composed shot.
"""

from __future__ import annotations

import logging
import math

import numpy as np

from .choreography import EffectSpec, Project
from .footage import FootageCatalog
from .plugins import Effect, EffectContext, Registry, TimeMap

log = logging.getLogger(__name__)


def make(spec: EffectSpec, registry: Registry) -> Effect:
    eff = registry.create("effects", spec.type, **spec.options)
    assert isinstance(eff, Effect)
    return eff


def shot_context(project: Project, tl, k: int, width: int, height: int, fps: int,
                 animatic: bool = False) -> EffectContext:
    """EffectContext for shot k of a timeline: its beats (and major beats) relative to its first frame."""
    shot = tl.shots[k]
    beats, strong = [], []
    for sec in tl.sections:
        beats += list(np.asarray(sec.beats, dtype=float))
        strong += list(np.asarray(sec.downbeats, dtype=float))
    rel = sorted(round(b - shot.start, 4) for b in beats if -1e-6 <= b - shot.start < shot.length)
    rel_strong = sorted(round(b - shot.start, 4) for b in strong if -1e-6 <= b - shot.start < shot.length)
    incoming = tl.shots[k - 1].transition_duration if k > 0 else 0.0
    return EffectContext(width, height, fps, shot.length, shot.end - shot.start, tuple(rel), tuple(rel_strong),
                         incoming, animatic)


def apply_time_effects(project: Project, tl, registry: Registry, catalog: FootageCatalog) -> int:
    """Give every clip slot in a shot with a retiming effect its TimeMap. Returns slots retimed.

    `catalog` gives an untrimmed clip's length."""
    from .clipsync import clip_beats

    table = clip_beats(project)
    trims = {str(project.resolve(c.path)): (c.start, c.end) for c in project.clips}
    o = project.output
    changed = 0
    for k, shot in enumerate(tl.shots):
        retimers = [e for e in (make(s, registry) for s in shot.effects) if e.retimes]
        if not retimers:
            continue
        if len(retimers) > 1:
            log.warning("Shot %d has %d retiming effects; only '%s' is used", k + 1, len(retimers), retimers[0].name)
        eff = retimers[0]
        ctx = shot_context(project, tl, k, o.width, o.height, o.fps)
        for slot in shot.slots:
            if slot.clip is None or slot.follows is not None:
                continue  # a slot continuing the previous shot stays continuous
            key = str(slot.clip)
            visual, lo, hi = table.get(key, ([], *trims.get(key, (0.0, None))))
            if hi is None:
                try:
                    hi = catalog.facts(slot.clip).duration
                except Exception:
                    hi = None
            hi = hi if hi is not None else slot.start + 10 * shot.length
            tm = eff.retime(ctx, visual, lo, hi, slot.start)
            if tm is None:
                continue
            slot.time_map, slot.start, slot.rate = tm, tm.start, 1.0
            if tm.anchors:
                slot.beat_hits = len(tm.anchors)
            changed += 1
    return changed


# ----------------------------------------------------------------------------- rendering helpers
def setpts_expr(tm: TimeMap) -> str:
    """A setpts expression that plays footage (seeked to tm.start) by the time map."""
    s = "((PTS-STARTPTS)*TB)"
    segs = tm.segments
    expr = ""
    for i in reversed(range(len(segs))):
        seg = segs[i]
        here = f"({seg.at:.5f}+({s}-{seg.src - tm.start:.5f})/{seg.speed:.5f})"
        expr = here if not expr else f"if(lt({s},{segs[i + 1].src - tm.start:.5f}),{here},{expr})"
    return f"{expr}/TB"


def frame_filter(tm: TimeMap | None, fps: int) -> str:
    """Brings retimed footage to the output frame rate, smoothing slow motion as the time map asks."""
    if tm is None or tm.smooth == "none" or all(s.speed >= 1 for s in tm.segments):
        return f"fps={fps}"
    if tm.smooth == "blend":
        return f"framerate=fps={fps}"
    if tm.smooth == "motion":
        return f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
    raise ValueError(f"Unknown slow-motion smoothing '{tm.smooth}' (none, blend or motion)")


def atempo_chain(speed: float) -> str:
    """atempo filters for any speed (each atempo takes 0.5..100)."""
    if abs(speed - 1.0) < 1e-4:
        return "anull"
    parts = []
    while speed < 0.5:
        parts.append(0.5)
        speed /= 0.5
    parts.append(speed)
    return ",".join(f"atempo={p:.5f}" for p in parts)


def audio_segments(tm: TimeMap, length: float, inp: str, out: str, fmt: str) -> str:
    """Split a clip's sound (seeked to tm.start) by the time map and time-stretch each part (pitch kept)."""
    segs = tm.segments
    n = len(segs)
    labels = [f"{out}_s{i}" for i in range(n)]
    parts = [f"[{inp}]{fmt},asetpts=PTS-STARTPTS,asplit={n}" + "".join(f"[{lb}_in]" for lb in labels)]
    for i, seg in enumerate(segs):
        a = seg.src - tm.start
        end = (segs[i + 1].src - tm.start) if i + 1 < n else tm.span(length) + 0.05
        if end - a <= 1e-3:
            end = a + 1e-3
        parts.append(f"[{labels[i]}_in]atrim=start={a:.5f}:end={end:.5f},asetpts=PTS-STARTPTS,"
                     f"{atempo_chain(seg.speed)}[{labels[i]}]")
    parts.append("".join(f"[{lb}]" for lb in labels) + f"concat=n={n}:v=0:a=1[{out}]")
    return ";".join(parts)


def describe_map(tm: TimeMap) -> str:
    if tm.anchors:
        speeds = [s.speed for s in tm.segments]
        return f"warp {len(tm.anchors)} beats x{min(speeds):.2f}..x{max(speeds):.2f}"
    speeds = "→".join(f"x{s.speed:.2f}" for s in tm.segments)
    at = f" lands {tm.landing:.2f}s" if tm.landing is not None and not math.isnan(tm.landing) else ""
    return f"ramp {speeds}{at}"

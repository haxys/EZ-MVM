"""Stable text dumps of resolved timelines and render plans, for the golden (characterization) tests."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


def _num(x):
    if isinstance(x, (float, np.floating)):
        v = round(float(x), 4)
        return 0.0 if v == 0 else v
    if isinstance(x, np.integer):
        return int(x)
    return x


def _clean(v):
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    return _num(v)


def timeline_json(tl) -> str:
    """Every field of every section, shot and slot that the render reads."""
    def tm(t):
        if t is None:
            return None
        return {"smooth": t.smooth, "segments": [[s.at, s.src, s.speed] for s in t.segments]}

    out = {
        "duration": tl.duration,
        "sections": [{"name": s.name, "start": s.start, "end": s.end, "color": s.color, "bpm": s.bpm,
                      "meter": str(s.meter), "spec_index": s.spec_index, "beats": list(map(float, s.beats)),
                      "downbeats": list(map(float, s.downbeats))} for s in tl.sections],
        "shots": [{"start": sh.start, "end": sh.end, "section": sh.section, "layout": sh.layout,
                   "transition": sh.transition, "transition_duration": sh.transition_duration, "label": sh.label,
                   "spec_index": sh.spec_index, "pattern": sh.pattern,
                   "effects": [{"type": e.type, "options": e.options} for e in sh.effects],
                   "slots": [{"name": sl.name, "clip": sl.clip.name if sl.clip else None, "start": sl.start,
                              "label": sl.label, "color": sl.color, "sync": sl.sync, "rate": sl.rate,
                              "beat_hits": sl.beat_hits, "audio": sl.audio, "volume": sl.volume,
                              "follows": sl.follows, "follow": sl.follow, "time_map": tm(sl.time_map)}
                             for sl in sh.slots]}
                  for sh in tl.shots],
    }
    return json.dumps(_clean(out), indent=1, ensure_ascii=False) + "\n"


def normalise(text: str, replacements: dict[str, str]) -> str:
    for old, new in sorted(replacements.items(), key=lambda kv: -len(kv[0])):
        if old:
            text = text.replace(old, new)
    return text


def read_script(cwd: Path, args: list[str]) -> str | None:
    for flag in ("-/filter_complex", "-filter_complex_script"):
        if flag in args:
            return (Path(cwd) / args[args.index(flag) + 1]).read_text(encoding="utf-8")
    return None

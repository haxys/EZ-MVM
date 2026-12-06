"""FFmpeg filter snippets and the output format, shared by every render stage."""

from __future__ import annotations

from dataclasses import dataclass

from ..plugins import Transition, TransitionContext

AUDIO_FMT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


def fit_filter(w: int, h: int, fit: str, align: float = 0.5) -> str:
    """Fit footage to a w x h panel. `align` places it across the panel: 0 = left edges meet, 0.5 = centred,
    1 = right edges meet (framing.align_fraction)."""
    if fit == "pad":
        x = "(ow-iw)/2" if align == 0.5 else f"(ow-iw)*{align:g}"
        return f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:{x}:(oh-ih)/2,setsar=1"
    if fit == "crop":
        pos = "" if align == 0.5 else f":(iw-ow)*{align:g}:(ih-oh)/2"
        return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}{pos},setsar=1"
    raise ValueError("output.fit must be 'crop' or 'pad'")


def scale_filter(w: int, h: int, fps: int, fit: str) -> str:
    if fit == "pad":
        geo = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    elif fit == "crop":
        geo = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    else:
        raise ValueError("output.fit must be 'crop' or 'pad'")
    return f"{geo},setsar=1,fps={fps},format=yuv420p"


@dataclass
class Format:
    width: int
    height: int
    fps: int
    fit: str
    crf: int
    preset: str


def _enable_any(times: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in times)


def pin_kept(trans: Transition, left: str, right: str, out: str, offset: float, duration: float,
             ctx: TransitionContext) -> str:
    """The transition's filter, with the new shot's continued panels (ctx.kept) laid back over it while it runs.

    A continued panel shows the same clip at the same place on both sides of the cut, so the new shot's
    pixels there are the old shot's, carrying on. Laying them over any transition leaves that part of the
    frame playing untouched, and only the rest animates. Transitions that look after continued panels
    themselves (keeps_continuity), cuts and cuts where nothing continues get their plain filter.
    """
    kw = {"ctx": ctx} if trans.layout_aware else {}
    if not ctx.kept or trans.keeps_continuity or not trans.uses_duration or duration <= 0:
        return trans.filter(left, right, out, offset, duration, **kw)
    rects = list(dict.fromkeys((p.x, p.y, p.w, p.h) for p in ctx.kept))  # mirrored slots repeat a rect
    n = len(rects)
    parts = [f"[{right}]split={n + 1}[{out}_in]" + "".join(f"[{out}_k{i}]" for i in range(n)),
             trans.filter(left, f"{out}_in", f"{out}_t", offset, duration, **kw)]
    cur = f"{out}_t"
    # Two frames past the end: transitions built from trimmed parts can end a frame late when the offset is
    # off the frame grid. Past the end the new shot shows there anyway, so the extra frames change nothing.
    span = duration + 2.0 / ctx.fps
    for i, (x, y, w, h) in enumerate(rects):
        nxt = out if i == n - 1 else f"{out}_p{i}"
        # The start of the new shot of the new shot, moved to where the transition runs.
        parts += [f"[{out}_k{i}]trim=duration={span:.4f},setpts=PTS-STARTPTS+{offset:.4f}/TB,"
                  f"crop={w}:{h}:{x}:{y}[{out}_c{i}]",
                  f"[{cur}][{out}_c{i}]overlay=x={x}:y={y}:eof_action=pass[{nxt}]"]
        cur = nxt
    return ";".join(parts)

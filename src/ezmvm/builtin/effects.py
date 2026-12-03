"""Built-in shot effects: speed ramp (fast into a beat, slow-motion after it) and beat pulse."""

from __future__ import annotations

import logging

from ezmvm.plugins import Effect, EffectContext, Param, Registry, Segment, TimeMap

log = logging.getLogger(__name__)

TOL = 0.06  # a beat this close to a cut doesn't count as inside the shot


def _inside(ctx: EffectContext, beats) -> list[float]:
    """Beats the viewer sees on this shot: after the incoming transition, before the next cut."""
    return [b for b in beats if max(TOL, ctx.incoming - TOL) < b < ctx.window - TOL]


class SpeedRamp(Effect):
    name = "speed_ramp"
    description = ("Plays the clip fast up to a beat, then in slow motion: the clip's marked visual beat "
                   "lands exactly on that music beat.")
    retimes = True
    params = (
        Param("fast", "Speed before the beat", 2.0, lo=1.0, hi=8.0, step=0.25,
              help="2 = twice as fast as recorded."),
        Param("slow", "Speed after the beat", 0.4, lo=0.1, hi=1.0, step=0.05,
              help="0.4 = 40% speed. 24/30 fps footage stutters below about 0.5 unless smoothed."),
        Param("land", "Land on", "middle", choices=("middle", "major", "first", "last"),
              help="Which music beat of the shot the marked moment lands on. 'major' prefers the first "
                   "beat of a bar, else the middle one."),
        Param("smooth", "Slow-motion frames", "none", choices=("none", "blend", "motion"),
              help="none: repeat frames (stutters). blend: cross-fade neighbouring frames (cheap, soft). "
                   "motion: motion-interpolate new frames (smoothest, but renders several times slower).",
              warnings=(("motion", "Motion smoothing makes these shots render several times slower."),)),
    )

    def landing(self, ctx: EffectContext) -> float | None:
        beats = _inside(ctx, ctx.beats)
        if not beats:
            return None
        land = self.option("land")
        if land == "first":
            return beats[0]
        if land == "last":
            return beats[-1]
        if land == "major":
            strong = _inside(ctx, ctx.strong)
            if strong:
                mid = beats[(len(beats) - 1) // 2]
                return min(strong, key=lambda b: abs(b - mid))
        return beats[(len(beats) - 1) // 2]

    def retime(self, ctx, visual, lo, hi, hint):
        fast, slow = self.option("fast"), self.option("slow")
        smooth = self.option("smooth")
        t = self.landing(ctx)
        if t is None:
            log.warning("A shot has no beat inside it to land a speed ramp on; it plays at normal speed")
            return None
        before, after = fast * t, slow * (ctx.length - t)
        first, last = lo + before, hi - after  # where the landing moment can be in the clip
        natural = hint + before
        marked = [v for v in visual if first - 1e-6 <= v <= last + 1e-6]
        if marked:
            v = min(marked, key=lambda b: abs(b - natural))
        else:
            if visual:
                log.warning("No marked beat of this clip leaves room for a %.2fx/%.2fx ramp; landing on the "
                            "frame at %.2fs instead", fast, slow, natural)
            v = min(max(natural, first), last) if first <= last else first
        if ctx.animatic and smooth == "motion":
            smooth = "none"  # previews stay fast
        return TimeMap((Segment(0.0, round(v - before, 4), fast), Segment(round(t, 4), round(v, 4), slow)),
                       smooth=smooth, landing=round(t, 4))


class Pulse(Effect):
    name = "pulse"
    description = ("On each beat a copy of the frame zooms in and fades out over the picture, so the "
                   "scene 'jumps' with the music. The picture underneath is untouched.")
    params = (
        Param("on", "Pulse on", "beats", choices=("beats", "major", "half"),
              help="beats: every beat. major: the first beat of each bar. half: every beat and the off-beats."),
        Param("zoom", "Zoom", 0.12, lo=0.01, hi=1.0, step=0.01, help="How much bigger the copy grows (0.12 = 12%)."),
        Param("opacity", "Strength", 0.5, lo=0.05, hi=1.0, step=0.05, help="Opacity of the copy at the beat."),
        Param("decay", "Fade time", 0.3, lo=0.05, hi=2.0, step=0.05, help="Seconds the copy takes to fade out."),
    )

    def times(self, ctx: EffectContext) -> list[float]:
        on = self.option("on")
        if on == "major":
            beats = list(ctx.strong)
        elif on == "half":
            b = list(ctx.beats)
            beats = sorted(b + [(x + y) / 2 for x, y in zip(b, b[1:])])
        else:
            beats = list(ctx.beats)
        return [round(b, 4) for b in beats if 0 <= b < ctx.length]

    def filter(self, ctx, inp, out):
        times = self.times(ctx)
        if not times:
            return None
        zoom, opacity, decay = self.option("zoom"), self.option("opacity"), self.option("decay")
        # k(t): 1 on a beat, falling linearly to 0 over `decay` seconds (beats closer than that overlap: max wins).

        def k(var: str) -> str:
            terms = [f"gte({var},{b})*clip(1-({var}-{b})/{decay},0,1)" for b in times]
            expr = terms[0]
            for term in terms[1:]:
                expr = f"max({expr},{term})"
            return expr

        W, H, fps = ctx.width, ctx.height, ctx.fps
        p = f"{out}_"
        # Zoom eases out: grows quickly right after the beat, then settles as it fades.
        z = f"1+{zoom}*(1-pow({k('it')},2))"
        alpha = f"255*{opacity}*{k('T')}"
        active = "+".join(f"between(t,{b},{b + decay})" for b in times)
        return (f"[{inp}]split[{p}a][{p}b];"
                f"[{p}b]zoompan=z='{z}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={W}x{H}:fps={fps},"
                f"format=yuv420p[{p}z];"
                f"color=c=black:s=2x2:r={fps}:d={ctx.length:.3f},format=gray,geq=lum='{alpha}',"
                f"scale={W}:{H},format=gray[{p}m];"
                f"[{p}z][{p}m]alphamerge[{p}za];"
                f"[{p}a][{p}za]overlay=format=auto:eof_action=pass:enable='{active}'[{out}]")


def register(registry: Registry) -> None:
    registry.register(SpeedRamp)
    registry.register(Pulse)

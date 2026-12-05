"""Built-in shot effects: speed ramp (fast into a beat, slow-motion after it), beat pulse, pop and shake.

Each effect is one class: `params` describe its options (the app builds its controls from them, and
`ezmvm effects` lists them), `retime` and/or `filter` do the work. Registering it below, or through an
`ezmvm.effects` entry point in another package, is all it takes to appear everywhere.
"""

from __future__ import annotations

import logging
import math

from ezmvm.plugins import Effect, EffectContext, Param, Registry, Segment, TimeMap, beat_times, on_param, per_beat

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
        on_param("Pulse on"),
        Param("zoom", "Zoom", 0.12, lo=0.01, hi=1.0, step=0.01, help="How much bigger the copy grows (0.12 = 12%)."),
        Param("opacity", "Strength", 0.5, lo=0.05, hi=1.0, step=0.05, help="Opacity of the copy at the beat."),
        Param("decay", "Fade time", 0.3, lo=0.05, hi=2.0, step=0.05, help="Seconds the copy takes to fade out."),
    )

    def times(self, ctx: EffectContext) -> list[float]:
        return beat_times(ctx, self.option("on"))

    def filter(self, ctx, inp, out):
        times = self.times(ctx)
        if not times:
            return None
        zoom, opacity, decay = self.option("zoom"), self.option("opacity"), self.option("decay")

        def k(var: str) -> str:
            """1 on a beat, falling linearly to 0 over `decay` seconds (beats closer than that: max wins)."""
            return per_beat(times, lambda b, _: f"gte({var},{b})*clip(1-({var}-{b})/{decay},0,1)")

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


class BeatPop(Effect):
    name = "beat_pop"
    description = ("On each beat the picture pops a little bigger from the centre, almost instantly, then "
                   "drops back to full frame as if gravity pulled it down (optionally with a small bounce).")
    params = (
        on_param("Pop on"),
        Param("amount", "Pop size", 0.06, lo=0.01, hi=0.5, step=0.01,
              help="How much bigger the picture gets at the top of the pop (0.06 = 6%)."),
        Param("fall", "Drop time", 0.25, lo=0.05, hi=2.0, step=0.05,
              help="Seconds it takes to fall back to full frame. It starts slowly and speeds up, like a drop."),
        Param("attack", "Rise time", 0.0, lo=0.0, hi=0.2, step=0.01,
              help="Seconds to reach full size after the beat. 0 = already full size on the beat's frame."),
        Param("bounce", "Bounce", 0.0, lo=0.0, hi=0.8, step=0.05,
              help="How much it bounces when it lands: 0 = none, 0.3 = a small hop (bounce² of the pop's height)."),
    )

    def envelope(self, var: str, times: list[float]) -> str:
        """0..1: how far up the picture is, per beat (a later beat during a drop pops it up again)."""
        a, T, e = self.option("attack"), self.option("fall"), self.option("bounce")

        def term(b: float, _next) -> str:
            d = f"({var}-{b + a:.4f})"  # time since the top of the pop
            land = "0"
            if e > 0:
                u = f"({d}-{T})/{T}"   # one hop of height e² taking 2e fall-times, like a ball bouncing
                land = f"if(lt({u},{2 * e:.4f}),max({u}*({2 * e:.4f}-{u}),0),0)"
            drop = f"if(lt({d},{T}),1-pow({d}/{T},2),{land})"
            rise = f"if(lt({d},0),({var}-{b})/{a},{drop})" if a > 0 else drop
            return f"if(lt({var},{b}),0,{rise})"
        return per_beat(times, term)

    def filter(self, ctx, inp, out):
        times = beat_times(ctx, self.option("on"))
        if not times:
            return None
        z = f"1+{self.option('amount')}*({self.envelope('it', times)})"
        return (f"[{inp}]zoompan=z='{z}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:"
                f"s={ctx.width}x{ctx.height}:fps={ctx.fps}[{out}]")


GOLDEN = 0.6180339887  # spreads each beat's shake direction around the circle


class BeatShake(Effect):
    name = "beat_shake"
    description = ("Each beat jolts the picture with a sudden screen shake that dies down before the next "
                   "beat, like a phone filming from on top of a bass speaker.")
    params = (
        on_param("Shake on"),
        Param("amount", "Strength", 0.015, lo=0.002, hi=0.1, step=0.005,
              help="How far the picture jumps at the beat, as a share of the frame height (0.015 = 1.5%)."),
        Param("decay", "Settle time", 0.35, lo=0.05, hi=2.0, step=0.05,
              help="Seconds until the shake has (almost) died down. A new beat always starts a fresh jolt."),
        Param("speed", "Rattle speed", 14.0, lo=2.0, hi=40.0, step=1.0,
              help="Shakes per second: low = a heavy wobble, high = a fast buzz."),
        Param("rotate", "Twist", 0.4, lo=0.0, hi=5.0, step=0.1,
              help="Degrees the picture also twists at the beat (0 = slide only)."),
    )

    def _wave(self, times: list[float], k: float, phase: float, var: str = "t") -> str:
        """A decaying wobble from -1 to 1: each beat restarts it (until the next beat) with its own direction."""
        rate, f = 3.0 / self.option("decay"), self.option("speed") * k  # 3 time constants: down to 5%

        def term(b: float, nxt: float | None) -> str:
            gate = f"gte({var},{b})" + (f"*lt({var},{nxt})" if nxt is not None else "")
            i = times.index(b)
            ph = 2 * math.pi * ((i * GOLDEN + phase) % 1.0)
            return f"{gate}*exp(-{rate:.4f}*({var}-{b}))*sin({2 * math.pi * f:.4f}*({var}-{b})+{ph:.4f})"
        return per_beat(times, term, combine="sum")

    def margin(self, ctx: EffectContext) -> int:
        """Pixels of mirrored border the shake may reveal (an even number, so chroma lines up)."""
        shift = self.option("amount") * ctx.height
        tilt = math.radians(self.option("rotate")) * (max(ctx.width, ctx.height) / 2 + shift)
        return 2 * math.ceil((shift + tilt + 2) / 2)

    def filter(self, ctx, inp, out):
        times = beat_times(ctx, self.option("on"))
        if not times:
            return None
        W, H = ctx.width, ctx.height
        m = self.margin(ctx)
        px = self.option("amount") * H
        dx = f"{px:.3f}*({self._wave(times, 1.0, 0.0)})"
        dy = f"{px:.3f}*({self._wave(times, 1.37, 0.25)})"
        chain = [f"pad={W + 2 * m}:{H + 2 * m}:{m}:{m}",
                 f"fillborders=left={m}:right={m}:top={m}:bottom={m}:mode=mirror"]
        if self.option("rotate") > 0:
            ang = f"{math.radians(self.option('rotate')):.5f}*({self._wave(times, 0.83, 0.6)})"
            chain.append(f"rotate=a='{ang}':c=black")
        chain.append(f"crop={W}:{H}:x='clip({m}+{dx},0,{2 * m})':y='clip({m}+{dy},0,{2 * m})':exact=1")
        return f"[{inp}]" + ",".join(chain) + f"[{out}]"


def register(registry: Registry) -> None:
    for cls in (SpeedRamp, Pulse, BeatPop, BeatShake):
        registry.register(cls)

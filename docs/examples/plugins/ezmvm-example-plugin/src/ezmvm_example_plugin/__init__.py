"""Three tiny plugins showing how to extend EZ-MVM without touching its code.

Install into the app's environment with:  uv pip install -e docs/examples/plugins/ezmvm-example-plugin
Then `ezmvm plugins` lists them, and the GUI shows them automatically.
"""

from ezmvm.plugins import Effect, Overlay, Param, Transition, beat_times, on_param, per_beat


class Blinds(Transition):
    name = "blinds"
    description = "Venetian blinds (example plugin)."

    def filter(self, left, right, out, offset, duration, **kw):
        size = int(self.options.get("size", 40))
        # xfade's custom mode: P runs from 1 to 0 over the transition; A is the old shot, B the new.
        expr = f"if(gt(mod(Y\\,{size})/{size}\\,P)\\,B\\,A)"
        return (f"[{left}][{right}]xfade=transition=custom:expr='{expr}':"
                f"duration={duration:.3f}:offset={offset:.3f}[{out}]")


class CinemaBars(Overlay):
    name = "cinema_bars"
    description = "Letterbox bars for a 2.39:1 look (example plugin)."

    def filter(self, ctx, inp, out):
        bar = max(0, int((ctx.height - ctx.width / float(self.options.get("ratio", 2.39))) / 2))
        return (f"[{inp}]drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,"
                f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill[{out}]")


class VignetteFlash(Effect):
    """A shot effect: one class, its options in `params`, its picture change in `filter`.

    The app builds the controls (and `ezmvm effects` the listing) from `params`; the render and the
    animatic both run `filter`. Nothing else to write.
    """

    name = "vignette_flash"
    description = "Darkens the edges of the frame on each beat (example plugin)."
    params = (
        on_param("Flash on", default="major"),
        Param("strength", "Strength", 0.6, lo=0.1, hi=1.0, step=0.05, help="How dark the edges get."),
        Param("decay", "Fade time", 0.25, lo=0.05, hi=1.0, step=0.05, help="Seconds to fade back."),
    )

    def filter(self, ctx, inp, out):
        times = beat_times(ctx, self.option("on"))  # seconds from the shot's first frame
        if not times:
            return None
        decay = self.option("decay")
        # 1 on each beat, fading to 0 over `decay` seconds (where beats overlap, the stronger wins).
        k = per_beat(times, lambda b, _: f"gte(t,{b})*clip(1-(t-{b})/{decay},0,1)")
        angle = f"PI/5*{self.option('strength')}*({k})"
        return f"[{inp}]vignette=angle='{angle}':eval=frame[{out}]"

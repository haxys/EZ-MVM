"""Two tiny plugins showing how to extend EZ-MVM without touching its code.

Install into the app's environment with:  uv pip install -e examples/ezmvm-example-plugin
Then `ezmvm plugins` lists them, and the GUI shows them automatically.
"""

from ezmvm.plugins import Overlay, Transition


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

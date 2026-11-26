"""Layout-aware transitions: moves between three-column and full-frame layouts.

Each transition splits the cut into three parts and concatenates them: the old shot up to the cut,
a short composite built from cheap per-frame filters (crop, overlay and drawbox masks whose
positions are expressions of time), and the new shot after the transition. This is ~20x faster than
a per-pixel `xfade` expression at 1080p.

In the composite, [a] is the tail of the old shot and [b] the head of the new one, both exactly
`duration` long. The column geometry comes from the layouts on either side of the cut.
"""

from __future__ import annotations

from ezmvm.plugins import Registry, Transition, TransitionContext


def ease(d: float, start: float = 0.0, span: float = 1.0) -> str:
    """Smoothstep progress 0 -> 1 over the part [start, start+span] of a transition lasting d seconds."""
    u = f"clip((t/{d:.4f}-{start})/{span},0,1)"
    return f"({u}*{u}*(3-2*{u}))"


def mask(out: str, d: float, W: int, H: int, fps: int, base: str,
         rects: list[tuple[str, int, int, str, str]]) -> str:
    """An animated black/white mask: solid rectangles (color, w, h, x, y) moved by overlay expressions.

    Geometry animates by moving fixed-size rectangles, because drawbox can't vary over time and
    per-pixel expressions (geq, custom xfade) are far too slow at 1080p.
    """
    src = lambda c, w, h: f"color=c={c}:s={w}x{h}:r={fps}:d={d:.4f}"
    parts = [f"{src(base, W, H)}[{out}_0]"]
    for i, (color, w, h, x, y) in enumerate(rects):
        parts.append(f"{src(color, w, h)}[{out}_r{i}]")
        parts.append(f"[{out}_{i}][{out}_r{i}]overlay=x='{x}':y='{y}'[{out}_{i + 1}]")
    parts.append(f"[{out}_{len(rects)}]format=gray,lut=c0='if(gt(val,128),255,0)'[{out}]")
    return ";".join(parts)


class ColumnTransition(Transition):
    layout_aware = True

    def composite(self, a: str, b: str, out: str, d: float, W: int, H: int, S: int, C: int, fps: int) -> str:
        raise NotImplementedError

    def filter(self, left, right, out, offset, duration, ctx: TransitionContext | None = None, **kw):
        if ctx is None:
            raise ValueError(f"'{self.name}' needs layout information")
        side, center = ctx.columns()
        o, d = out, duration
        parts = [
            f"[{left}]split[{o}_a1][{o}_a2]",
            f"[{o}_a1]trim=end={offset:.4f},setpts=PTS-STARTPTS[{o}_pre]",
            f"[{o}_a2]trim=start={offset:.4f}:duration={d:.4f},setpts=PTS-STARTPTS[{o}_ta]",
            f"[{right}]split[{o}_b1][{o}_b2]",
            f"[{o}_b1]trim=duration={d:.4f},setpts=PTS-STARTPTS[{o}_tb]",
            f"[{o}_b2]trim=start={d:.4f},setpts=PTS-STARTPTS[{o}_post]",
            self.composite(f"{o}_ta", f"{o}_tb", f"{o}_mid", d, ctx.width, ctx.height, side, center, ctx.fps),
            f"[{o}_mid]format=yuv420p,settb=AVTB[{o}_midf]",
            f"[{o}_pre][{o}_midf][{o}_post]concat=n=3:v=1:a=0[{o}]",
        ]
        return ";".join(parts)

    @staticmethod
    def masked(base: str, top: str, out: str, mask_chain: str, mask_label: str) -> str:
        """Overlay [top] on [base] wherever the mask is white."""
        return f"{mask_chain};[{top}][{mask_label}]alphamerge[{out}_t];[{base}][{out}_t]overlay=format=auto[{out}]"

    @staticmethod
    def window(W: int, H: int, hw: str, hh: str, color: str) -> list[tuple[str, int, int, str, str]]:
        """Four bars covering everything outside a centred window of half-size (hw, hh)."""
        return [(color, W, H, f"{W / 2}-{hw}-{W}", "0"), (color, W, H, f"{W / 2}+{hw}", "0"),
                (color, W, H, "0", f"{H / 2}-{hh}-{H}"), (color, W, H, "0", f"{H / 2}+{hh}")]


class ColumnsOut(ColumnTransition):
    name = "columns_out"
    description = "Old shot splits into three columns that fly apart (left, right, down). Great out of a triptych."

    def composite(self, a, b, out, d, W, H, S, C, fps):
        e = ease(d)
        return (f"[{a}]split=3[{out}_l][{out}_c][{out}_r];"
                f"[{out}_l]crop={S}:{H}:0:0[{out}_lc];[{out}_c]crop={C}:{H}:{S}:0[{out}_cc];"
                f"[{out}_r]crop={S}:{H}:{W - S}:0[{out}_rc];"
                f"[{b}][{out}_lc]overlay=x='-{e}*{S}':y=0[{out}_1];"
                f"[{out}_1][{out}_rc]overlay=x='{W - S}+{e}*{S}':y=0[{out}_2];"
                f"[{out}_2][{out}_cc]overlay=x={S}:y='{e}*{H}'[{out}]")


class ColumnsIn(ColumnTransition):
    name = "columns_in"
    description = "New shot slides in as three columns (from left, right and top). Great into a triptych."

    def composite(self, a, b, out, d, W, H, S, C, fps):
        r = f"(1-{ease(d)})"
        return (f"[{b}]split=3[{out}_l][{out}_c][{out}_r];"
                f"[{out}_l]crop={S}:{H}:0:0[{out}_lc];[{out}_c]crop={C}:{H}:{S}:0[{out}_cc];"
                f"[{out}_r]crop={S}:{H}:{W - S}:0[{out}_rc];"
                f"[{a}][{out}_lc]overlay=x='-{r}*{S}':y=0[{out}_1];"
                f"[{out}_1][{out}_rc]overlay=x='{W - S}+{r}*{S}':y=0[{out}_2];"
                f"[{out}_2][{out}_cc]overlay=x={S}:y='-{r}*{H}'[{out}]")


class CenterExpand(ColumnTransition):
    name = "center_expand"
    description = "New shot opens in the centre column, then widens to fill the frame. Triptych to single."

    def composite(self, a, b, out, d, W, H, S, C, fps):
        e1, e2 = ease(d, 0, 0.4), ease(d, 0.4, 0.6)
        hw = f"({C / 2}+{(W - C) / 2}*{e2})"
        hh = f"({H / 2}*{e1})"
        # White (new shot) inside the growing window, black bars outside it.
        m = mask(f"{out}_m", d, W, H, fps, "white", self.window(W, H, hw, hh, "black"))
        return self.masked(a, b, out, m, f"{out}_m")


class CenterCollapse(ColumnTransition):
    name = "center_collapse"
    description = "Old shot narrows to the centre column, then closes, revealing the new one. Single to triptych."

    def composite(self, a, b, out, d, W, H, S, C, fps):
        f1, f2 = ease(d, 0, 0.6), ease(d, 0.6, 0.4)
        hw = f"({W / 2}-{(W - C) / 2}*{f1})"
        hh = f"({H / 2}*(1-{f2}))"
        # Black (old shot) inside the shrinking window, white (new shot) bars outside it.
        m = mask(f"{out}_m", d, W, H, fps, "black", self.window(W, H, hw, hh, "white"))
        return self.masked(a, b, out, m, f"{out}_m")


class ColumnCascade(ColumnTransition):
    name = "column_cascade"
    description = "Each column wipes down to the new shot in turn, left to right."

    def composite(self, a, b, out, d, W, H, S, C, fps):
        cols = [(0, S), (S, C), (S + C, W - S - C)]
        rects = [("white", w, H, str(x), f"-{H}+{H}*{ease(d, 0.2 * i, 0.6)}") for i, (x, w) in enumerate(cols)]
        m = mask(f"{out}_m", d, W, H, fps, "black", rects)
        return self.masked(a, b, out, m, f"{out}_m")


def register(registry: Registry) -> None:
    for cls in (ColumnsOut, ColumnsIn, CenterExpand, CenterCollapse, ColumnCascade):
        registry.register(cls)

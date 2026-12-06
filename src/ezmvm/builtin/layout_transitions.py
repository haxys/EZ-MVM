"""Layout-aware transitions: moves between full-frame, two-column (split) and three-column layouts.

Each transition splits the cut into three parts and concatenates them: the old shot up to the cut,
a short composite built from cheap per-frame filters (crop, overlay and drawbox masks whose
positions are expressions of time), and the new shot after the transition. This is ~20x faster than
a per-pixel `xfade` expression at 1080p.

In the composite, [a] is the tail of the old shot and [b] the head of the new one, both exactly
`duration` long. The column geometry comes from the layouts on either side of the cut.

Panels that change width (squeeze_in / squeeze_out, seam_shift) can't be animated with `crop`, whose size
is fixed when the graph starts. A panel whose clip continues across the cut keeps its footage still (the
renderer keeps a continued clip where it was on screen, see ezmvm/framing.py), and the moving seam just
reveals or covers it. A panel with a new clip slides its footage by half the width it gains or loses, so
it stays centred, and whatever spills over is covered by the neighbouring panel.
"""

from __future__ import annotations

from typing import ClassVar

from ezmvm.plugins import LayoutChange, Registry, Transition, TransitionContext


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

    def composite(self, a: str, b: str, out: str, d: float, W: int, H: int, S: int, C: int, fps: int,
                  ctx: TransitionContext) -> str:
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
            self.composite(f"{o}_ta", f"{o}_tb", f"{o}_mid", d, ctx.width, ctx.height, side, center, ctx.fps,
                           ctx),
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

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        e = ease(d)
        return (f"[{a}]split=3[{out}_l][{out}_c][{out}_r];"
                f"[{out}_l]crop={S}:{H}:0:0[{out}_lc];[{out}_c]crop={C}:{H}:{S}:0[{out}_cc];"
                f"[{out}_r]crop={S}:{H}:{W - S}:0[{out}_rc];"
                f"[{b}][{out}_lc]overlay=x='-{e}*{S}':y=0[{out}_1];"
                f"[{out}_1][{out}_rc]overlay=x='{W - S}+{e}*{S}':y=0[{out}_2];"
                f"[{out}_2][{out}_cc]overlay=x={S}:y='{e}*{H}'[{out}]")


class ColumnsIn(ColumnTransition):
    name = "columns_in"
    auto_priority = 10

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return (change.panels_before, change.panels_after) == (1, 3)
    description = "New shot slides in as three columns (from left, right and top). Great into a triptych."

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        r = f"(1-{ease(d)})"
        return (f"[{b}]split=3[{out}_l][{out}_c][{out}_r];"
                f"[{out}_l]crop={S}:{H}:0:0[{out}_lc];[{out}_c]crop={C}:{H}:{S}:0[{out}_cc];"
                f"[{out}_r]crop={S}:{H}:{W - S}:0[{out}_rc];"
                f"[{a}][{out}_lc]overlay=x='-{r}*{S}':y=0[{out}_1];"
                f"[{out}_1][{out}_rc]overlay=x='{W - S}+{r}*{S}':y=0[{out}_2];"
                f"[{out}_2][{out}_cc]overlay=x={S}:y='-{r}*{H}'[{out}]")


class CenterExpand(ColumnTransition):
    name = "center_expand"
    auto_priority = 10

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return (change.panels_before, change.panels_after) == (3, 1)
    description = "New shot opens in the centre column, then widens to fill the frame. Triptych to single."
    beats = 2  # opens on the first beat, widens on the second

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        e1, e2 = ease(d, 0, 0.5), ease(d, 0.5, 0.5)
        hw = f"({C / 2}+{(W - C) / 2}*{e2})"
        hh = f"({H / 2}*{e1})"
        # White (new shot) inside the growing window, black bars outside it.
        m = mask(f"{out}_m", d, W, H, fps, "white", self.window(W, H, hw, hh, "black"))
        return self.masked(a, b, out, m, f"{out}_m")


class CenterCollapse(ColumnTransition):
    name = "center_collapse"
    description = "Old shot narrows to the centre column, then closes, revealing the new one. Single to triptych."
    beats = 2  # narrows on the first beat, closes on the second

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        f1, f2 = ease(d, 0, 0.5), ease(d, 0.5, 0.5)
        hw = f"({W / 2}-{(W - C) / 2}*{f1})"
        hh = f"({H / 2}*(1-{f2}))"
        # Black (old shot) inside the shrinking window, white (new shot) bars outside it.
        m = mask(f"{out}_m", d, W, H, fps, "black", self.window(W, H, hw, hh, "white"))
        return self.masked(a, b, out, m, f"{out}_m")


class ColumnCascade(ColumnTransition):
    name = "column_cascade"
    auto_priority = 1

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return True  # any change of layout: the fallback
    description = "Each column wipes down to the new shot in turn, left to right (two or three columns)."
    reverse: ClassVar[bool] = False  # right to left
    beats = 3  # one column per beat

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        # The new layout's columns if it has any, else the old one's, else thirds.
        cols = next((sp for sp in (ctx.column_spans(ctx.to_panels), ctx.column_spans(ctx.from_panels))
                     if sp and len(sp) > 1), None) or [(0, S), (S, C), (S + C, W - S - C)]
        if self.reverse:
            cols = cols[::-1]
        # Columns drop one after another, each in its own equal share, so at 3 beats each lands on a beat.
        step = 1 / len(cols)
        rects = [("white", w, H, str(x), f"-{H}+{H}*{ease(d, step * i, step)}") for i, (x, w) in enumerate(cols)]
        m = mask(f"{out}_m", d, W, H, fps, "black", rects)
        return self.masked(a, b, out, m, f"{out}_m")


class ColumnCascadeReverse(ColumnCascade):
    name = "column_cascade_reverse"
    description = "Each column wipes down to the new shot in turn, right to left (two or three columns)."
    reverse = True

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return False


# ----------------------------------------------------------------------------- two-up (split)
def halves(src: str, out: str, M: int, W: int, H: int, keep: bool = False) -> str:
    """Split [src] into [out_l] (0..M) and [out_r] (M..W); with keep, also pass it on as [out_f]."""
    n = 3 if keep else 2
    labels = f"[{out}_f][{out}_l0][{out}_r0]" if keep else f"[{out}_l0][{out}_r0]"
    return (f"[{src}]split={n}{labels};[{out}_l0]crop={M}:{H}:0:0[{out}_l];"
            f"[{out}_r0]crop={W - M}:{H}:{M}:0[{out}_r]")


class SplitTransition(ColumnTransition):
    """A transition built around the seam of a two-column layout (`M`, its x) on either side of the cut."""

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        return self.split(a, b, out, d, W, H, ctx.split_point(), fps)

    def split(self, a: str, b: str, out: str, d: float, W: int, H: int, M: int, fps: int) -> str:
        raise NotImplementedError


class SplitOpen(SplitTransition):
    name = "split_open"
    auto_priority = 10

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return (change.panels_before, change.panels_after) == (2, 1)
    description = "Old shot parts at the seam; its halves slide off left and right to reveal the new one. Out of a split."

    def split(self, a, b, out, d, W, H, M, fps):
        e = ease(d)
        return (f"{halves(a, out + 'a', M, W, H)};"
                f"[{b}][{out}a_l]overlay=x='-{e}*{M}':y=0[{out}_1];"
                f"[{out}_1][{out}a_r]overlay=x='{M}+{e}*{W - M}':y=0[{out}]")


class SplitClose(SplitTransition):
    name = "split_close"
    auto_priority = 10

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return (change.panels_before, change.panels_after) == (1, 2)
    description = "New shot slides in as two halves, from the left and right, meeting at the seam. Into a split."

    def split(self, a, b, out, d, W, H, M, fps):
        r = f"(1-{ease(d)})"
        return (f"{halves(b, out + 'b', M, W, H)};"
                f"[{a}][{out}b_l]overlay=x='-{r}*{M}':y=0[{out}_1];"
                f"[{out}_1][{out}b_r]overlay=x='{M}+{r}*{W - M}':y=0[{out}]")


class SplitSlide(SplitTransition):
    name = "split_slide"
    auto_priority = 10

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return (change.panels_before, change.panels_after) == (2, 2) and change.same_seam
    description = "Counter-slide: the left half pushes up and the right half pushes down to the new shot. Split to split."

    left_up: ClassVar[bool] = True  # False: the left half pushes down and the right half up

    def split(self, a, b, out, d, W, H, M, fps):
        e = ease(d)
        up, down = (f"-{e}*{H}", f"{e}*{H}")             # where the old half goes
        from_below, from_above = (f"{H}-{e}*{H}", f"-{H}+{e}*{H}")  # where the new half comes from
        la, lb, ra, rb = ((up, from_below, down, from_above) if self.left_up
                          else (down, from_above, up, from_below))
        return (f"{halves(a, out + 'a', M, W, H, keep=True)};{halves(b, out + 'b', M, W, H)};"
                f"[{out}a_f][{out}a_l]overlay=x=0:y='{la}'[{out}_1];"
                f"[{out}_1][{out}b_l]overlay=x=0:y='{lb}'[{out}_2];"
                f"[{out}_2][{out}a_r]overlay=x={M}:y='{ra}'[{out}_3];"
                f"[{out}_3][{out}b_r]overlay=x={M}:y='{rb}'[{out}]")


class SplitSlideReverse(SplitSlide):
    name = "split_slide_reverse"
    description = "Counter-slide: the left half pushes down and the right half pushes up to the new shot. Split to split."
    left_up = False

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return False


class Squeeze(SplitTransition):
    """Two halves <-> three columns: the centre column opens (or closes) at the seam, squeezing the sides.

    The sides show the two-column shot (old for squeeze_in, new for squeeze_out), the centre the
    three-column one.
    """

    opening: ClassVar[bool] = True
    keeps_continuity = True  # continued halves stay still; the seam just covers them

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        M = ctx.split_point()
        f = ease(d) if self.opening else f"(1-{ease(d)})"
        xl = f"({M}+{S - M}*{f})"          # right edge of the left panel
        xr = f"({M}+{S + C - M}*{f})"      # left edge of the right panel
        sides, centre = (a, b) if self.opening else (b, a)
        # Slide each half by half of what it loses, so it stays centred in its narrowing panel; a half whose
        # clip continues stays still (the triptych shows the same pixels of it).
        ldx = "0" if ctx.unchanged(0, S) else f"({xl}-{M})/2"
        rdx = "0" if ctx.unchanged(S + C, W) else f"({xr}-{M})/2"
        body = (f"{halves(sides, out + 's', M, W, H, keep=True)};"
                f"[{out}s_f][{out}s_l]overlay=x='{ldx}':y=0[{out}_1];"
                f"[{out}_1][{out}s_r]overlay=x='{M}+{rdx}':y=0[{out}_2]")
        m = mask(f"{out}_m", d, W, H, fps, "white",
                 [("black", W, H, f"{xl}-{W}", "0"), ("black", W, H, xr, "0")])
        return f"{body};" + self.masked(f"{out}_2", centre, out, m, f"{out}_m")


class SqueezeIn(Squeeze):
    name = "squeeze_in"
    auto_priority = 10

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return (change.panels_before, change.panels_after) == (2, 3)
    description = "A third clip squeezes in at the seam, pushing the two halves out into an equal three-way split."
    opening = True


class SqueezeOut(Squeeze):
    name = "squeeze_out"
    auto_priority = 10

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return (change.panels_before, change.panels_after) == (3, 2)
    description = "The centre column squeezes shut, and the side columns widen into two halves."
    opening = False


class SeamShift(ColumnTransition):
    """Two columns -> two columns with the seam somewhere else (halves <-> 2/3 + 1/3, or 2/3 left <-> right).

    The seam slides to its new place. A panel that grows shows the new shot (its footage is already wide
    enough), a panel that shrinks keeps the old one. A panel whose clip continues across the cut stays
    still while the seam reveals or covers it; one with a new clip stays centred as it resizes.
    """

    name = "seam_shift"
    keeps_continuity = True  # continued panels stay still; the seam reveals or covers them
    auto_priority = 10

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return (change.panels_before, change.panels_after) == (2, 2) and not change.same_seam
    description = "The seam between two columns slides to its new place, resizing both panels (e.g. halves to 2/3 + 1/3)."

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        half = (W // 2) // 2 * 2
        m0, m1 = ctx.seam(ctx.from_panels), ctx.seam(ctx.to_panels)
        m0 = m0 if m0 is not None else half
        m1 = m1 if m1 is not None else half
        x = f"({m0}+{m1 - m0}*{ease(d)})"
        (ls, lw), (rs, rx) = ((b, m1), (a, m0)) if m1 >= m0 else ((a, m0), (b, m1))
        rw = W - rx
        lo, hi = min(m0, m1), max(m0, m1)  # each side's columns on both sides of the cut: 0..lo and hi..W
        lx = "0" if ctx.unchanged(0, lo) else f"({x}-{lw})/2"
        rx_ = str(rx) if ctx.unchanged(hi, W) else f"{x}+({W}-{x}-{rw})/2"
        canvas = lambda n: f"color=c=black:s={W}x{H}:r={fps}:d={d:.4f}[{out}_{n}]"
        parts = [f"[{ls}]crop={lw}:{H}:0:0[{out}_l]", f"[{rs}]crop={rw}:{H}:{rx}:0[{out}_r]",
                 canvas("cl"), canvas("cr"),
                 f"[{out}_cl][{out}_l]overlay=x='{lx}':y=0[{out}_lf]",
                 f"[{out}_cr][{out}_r]overlay=x='{rx_}':y=0[{out}_rf]"]
        m = mask(f"{out}_m", d, W, H, fps, "black", [("white", W, H, f"{x}-{W}", "0")])
        return ";".join(parts) + ";" + self.masked(f"{out}_rf", f"{out}_lf", out, m, f"{out}_m")


# ----------------------------------------------------------------------------- per-panel swaps
class PanelTransition(ColumnTransition):
    keeps_continuity = True

    """Swaps only the parts of the frame whose clip changes; clips that continue carry on untouched.

    Each changed panel (or the part of it that changes, e.g. where a continued clip is revealed past its
    old panel) runs FFmpeg's xfade between its old and new content, cropped to that rectangle, and is
    laid back over the new shot. When nothing continues, the whole frame is one panel. Panels on the left of the frame use `left_mode`, on the right `right_mode`, in the
    middle `mode`, so slides come in from the nearest edge.
    """

    mode: ClassVar[str] = "fade"
    left_mode: ClassVar[str | None] = None
    right_mode: ClassVar[str | None] = None

    def mode_for(self, x: int, w: int, W: int) -> str:
        mid = x + w / 2
        if mid < W / 3 and self.left_mode:
            return self.left_mode
        if mid > 2 * W / 3 and self.right_mode:
            return self.right_mode
        return self.mode

    def composite(self, a, b, out, d, W, H, S, C, fps, ctx):
        rects = ([(pn.x, pn.y, pn.w, pn.h) for pn in ctx.changed] if ctx.changed is not None
                 else [(0, 0, W, H)])
        rects = list(dict.fromkeys(rects))  # mirrored layouts repeat a slot; a rect is one panel
        if not rects:  # nothing changes: a plain cut
            return f"[{b}]null[{out}]"
        n = len(rects)
        parts = [f"[{a}]split={n}" + "".join(f"[{out}_a{i}]" for i in range(n)),
                 f"[{b}]split={n + 1}[{out}_base]" + "".join(f"[{out}_b{i}]" for i in range(n))]
        cur = f"{out}_base"
        # xfade needs the transition to end a frame before its inputs do.
        xd = max(1.0 / fps, d - 1.0 / fps)
        for i, (x, y, w, h) in enumerate(rects):
            nxt = out if i == n - 1 else f"{out}_o{i}"
            parts += [f"[{out}_a{i}]crop={w}:{h}:{x}:{y}[{out}_pa{i}]",
                      f"[{out}_b{i}]crop={w}:{h}:{x}:{y}[{out}_pb{i}]",
                      f"[{out}_pa{i}][{out}_pb{i}]xfade=transition={self.mode_for(x, w, W)}:"
                      f"duration={xd:.4f}:offset=0[{out}_x{i}]",
                      f"[{cur}][{out}_x{i}]overlay=x={x}:y={y}:eof_action=pass[{nxt}]"]
            cur = nxt
        return ";".join(parts)


# name -> (description, mode, left_mode, right_mode)
PANEL_MODES = {
    "panel_drop": ("The new clip drops in from the top over the old one, only in the panels that change.",
                   "coverdown", None, None),
    "panel_push": ("The new clip drops in from the top while the old one drops out through the bottom.",
                   "slidedown", None, None),
    "panel_slide": ("The new clip slides in over the old one from the nearest side of the frame.",
                    "coverleft", "coverright", "coverleft"),
    "panel_shove": ("The new clip slides in from the nearest side, pushing the old one out the other way.",
                    "slideleft", "slideright", "slideleft"),
    "panel_pulse": ("The old clip pulses (zooms in) and resolves into the new one.", "zoomin", None, None),
    "panel_flash": ("The changing panels flash white into the new clip.", "fadewhite", None, None),
    "panel_fade": ("The changing panels crossfade; the rest keep playing.", "fade", None, None),
}


def panel_transition(mode: str) -> PanelTransition:
    """A per-panel swap running FFmpeg's xfade `mode` in each changing panel (the plain xfade transitions use
    it when some panels carry on)."""
    cls = type(f"Panel_xfade_{mode}", (PanelTransition,), {"name": f"panel_{mode}", "mode": mode,
                                                         "__module__": __name__})
    return cls()


def register(registry: Registry) -> None:
    for cls in (ColumnsOut, ColumnsIn, CenterExpand, CenterCollapse, ColumnCascade, ColumnCascadeReverse,
                SplitOpen, SplitClose, SplitSlide, SplitSlideReverse, SqueezeIn, SqueezeOut, SeamShift):
        registry.register(cls)
    for name, (desc, mode, left, right) in PANEL_MODES.items():
        if name == PanelDrop.name:
            continue  # its own class below: it is also auto-fill's pick for continued clips
        registry.register(type(f"Panel_{name}", (PanelTransition,), {
            "name": name, "description": desc, "mode": mode, "left_mode": left, "right_mode": right,
            "__module__": __name__}))
    registry.register(PanelDrop)


class PanelDrop(PanelTransition):
    """panel_drop is auto-fill's pick whenever the new shot continues a clip: only the changing panels move."""

    name = "panel_drop"
    description, mode, left_mode, right_mode = PANEL_MODES["panel_drop"]
    auto_priority = 100

    @classmethod
    def suits(cls, change: LayoutChange) -> bool:
        return change.follows

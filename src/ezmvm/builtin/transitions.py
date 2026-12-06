"""Built-in transitions: a hard cut plus FFmpeg's xfade family."""

from __future__ import annotations

from ezmvm.builtin.layout_transitions import panel_transition
from ezmvm.plugins import Registry, Transition, TransitionContext


class Cut(Transition):
    name = "cut"
    description = "Hard cut on the beat."
    uses_duration = False

    def filter(self, left, right, out, offset, duration, **kw):
        return f"[{left}][{right}]concat=n=2:v=1:a=0[{out}]"


class XfadeTransition(Transition):
    """Base for transitions implemented by FFmpeg's `xfade` filter."""

    mode: str = "fade"
    # Given the panels, a cut where some panels carry on runs the xfade only in the panels that change
    # (each in its own rectangle), so a continued clip keeps playing untouched.
    layout_aware = True
    keeps_continuity = True

    def filter(self, left, right, out, offset, duration, ctx: TransitionContext | None = None, **kw):
        if ctx is not None and ctx.kept:
            return panel_transition(self.mode).filter(left, right, out, offset, duration, ctx=ctx)
        return f"[{left}][{right}]xfade=transition={self.mode}:duration={duration:.3f}:offset={offset:.3f}[{out}]"


# name -> (xfade mode, description). Names are ours, so they stay stable even if FFmpeg renames modes.
XFADE_MODES = {
    "fade": ("fade", "Crossfade."),
    "fadeblack": ("fadeblack", "Dip to black."),
    "fadewhite": ("fadewhite", "Dip to white (a 'flash')."),
    "dissolve": ("dissolve", "Pixel dissolve."),
    "wipeleft": ("wipeleft", "Wipe from right to left."),
    "wiperight": ("wiperight", "Wipe from left to right."),
    "wipeup": ("wipeup", "Wipe upward."),
    "wipedown": ("wipedown", "Wipe downward."),
    "slideleft": ("slideleft", "Push the old shot out to the left."),
    "slideright": ("slideright", "Push the old shot out to the right."),
    "slideup": ("slideup", "Push the old shot out upward."),
    "slidedown": ("slidedown", "Push the old shot out downward."),
    "smoothleft": ("smoothleft", "Soft-edged wipe to the left."),
    "smoothright": ("smoothright", "Soft-edged wipe to the right."),
    "smoothup": ("smoothup", "Soft-edged wipe upward."),
    "smoothdown": ("smoothdown", "Soft-edged wipe downward."),
    "circleopen": ("circleopen", "Iris open."),
    "circleclose": ("circleclose", "Iris close."),
    "radial": ("radial", "Clock wipe."),
    "pixelize": ("pixelize", "Pixelate through."),
    "zoomin": ("zoomin", "Zoom into the next shot."),
    "hblur": ("hblur", "Horizontal blur through."),
    "distance": ("distance", "Distance-field morph."),
    "squeezeh": ("squeezeh", "Squeeze horizontally."),
    "squeezev": ("squeezev", "Squeeze vertically."),
}


def register(registry: Registry) -> None:
    registry.register(Cut)
    for name, (mode, desc) in XFADE_MODES.items():
        cls = type(f"Xfade_{name}", (XfadeTransition,), {"name": name, "mode": mode, "description": desc,
                                                          "__module__": __name__})
        registry.register(cls)

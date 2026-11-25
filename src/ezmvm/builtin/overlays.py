"""Built-in overlays."""

from __future__ import annotations

from ezmvm.plugins import Overlay, Registry

_POSITIONS = {
    "top-left": ("{m}", "{m}"),
    "top-right": ("W-w-{m}", "{m}"),
    "bottom-left": ("{m}", "H-h-{m}"),
    "bottom-right": ("W-w-{m}", "H-h-{m}"),
    "center": ("(W-w)/2", "(H-h)/2"),
}


class Watermark(Overlay):
    """Options: path (image), position, opacity (0-1), scale (fraction of video width), margin (px)."""

    name = "watermark"
    description = "Overlay an image (e.g. a logo) in a corner of the video."

    def filter(self, ctx, inp, out):
        path = self.options.get("path")
        if not path:
            raise ValueError("watermark overlay needs a 'path' to an image")
        position = self.options.get("position", "bottom-right")
        if position not in _POSITIONS:
            raise ValueError(f"watermark position must be one of {', '.join(_POSITIONS)}")
        opacity = float(self.options.get("opacity", 0.6))
        width = max(2, int(ctx.width * float(self.options.get("scale", 0.12))) // 2 * 2)
        margin = int(self.options.get("margin", round(ctx.height * 0.03)))
        idx = ctx.add_input("-i", str(ctx.resolve(path)))
        x, y = (p.format(m=margin) for p in _POSITIONS[position])
        wm = f"wm{idx}"
        return (f"[{idx}:v]format=rgba,scale={width}:-2,colorchannelmixer=aa={opacity:.3f}[{wm}];"
                f"[{inp}][{wm}]overlay=x={x}:y={y}:format=auto[{out}]")


def register(registry: Registry) -> None:
    registry.register(Watermark)

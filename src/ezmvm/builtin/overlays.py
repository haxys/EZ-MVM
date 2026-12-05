"""Built-in overlays."""

from __future__ import annotations

from ezmvm.media import raster_image
from ezmvm.plugins import Overlay, Registry

_POSITIONS = {
    "top-left": ("{m}", "{m}"),
    "top-right": ("W-w-{m}", "{m}"),
    "bottom-left": ("{m}", "H-h-{m}"),
    "bottom-right": ("W-w-{m}", "H-h-{m}"),
    "center": ("(W-w)/2", "(H-h)/2"),
}


class Watermark(Overlay):
    """Options: path (image: PNG, SVG, WebP, JPEG), position (a corner or center), opacity (0-1), scale (fraction of video width), margin (px)."""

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
        x, y = (p.format(m=margin) for p in _POSITIONS[position])
        if ctx.animatic and not ctx.resolve(path).exists():
            # Preview without the image: a translucent box where the watermark will sit.
            h = max(2, width // 2 // 2 * 2)
            x, y = (e.replace("W", str(ctx.width)).replace("H", str(ctx.height))
                    .replace("w", str(width)).replace("h", str(h)) for e in (x, y))
            return (f"[{inp}]drawbox=x={x}:y={y}:w={width}:h={h}:color=white@{opacity * 0.6:.2f}:t=fill,"
                    f"drawbox=x={x}:y={y}:w={width}:h={h}:color=white:t=2[{out}]")
        # PNG, WebP and SVG keep their transparency (SVGs are drawn at the watermark's size, so they stay sharp).
        idx = ctx.add_input("-i", str(raster_image(ctx.resolve(path), width)))
        wm = f"wm{idx}"
        return (f"[{idx}:v]format=rgba,scale={width}:-2,colorchannelmixer=aa={opacity:.3f}[{wm}];"
                f"[{inp}][{wm}]overlay=x={x}:y={y}:format=auto[{out}]")


def register(registry: Registry) -> None:
    registry.register(Watermark)

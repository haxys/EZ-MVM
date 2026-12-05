"""Built-in exporters: OpenTimelineIO, which Kdenlive (25.04 and later) imports, as do DaVinci Resolve and
(through adapters) other editors."""

from __future__ import annotations

from pathlib import Path

from ezmvm.export.model import Cut, EditList, Track
from ezmvm.plugins import Exporter, Registry

# OTIO's marker colors, as RGB. Kdenlive turns each into its closest guide category.
MARKER_COLORS = {
    "RED": (220, 50, 50), "PINK": (230, 120, 170), "ORANGE": (230, 140, 40), "YELLOW": (220, 200, 40),
    "GREEN": (50, 170, 80), "CYAN": (40, 180, 200), "BLUE": (50, 90, 220), "PURPLE": (140, 70, 200),
    "MAGENTA": (210, 50, 200), "WHITE": (240, 240, 240), "BLACK": (20, 20, 20),
}
PLACEHOLDER_GRAY = "#808080"


def _rgb(color: str | None) -> tuple[int, int, int] | None:
    h = (color or "").lstrip("#")
    if len(h) != 6:
        return None
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return None


def marker_color(color: str) -> str:
    """The OTIO marker color nearest to a "#rrggbb" color (named colors: green)."""
    rgb = _rgb(color)
    if rgb is None:
        return "GREEN"
    return min(MARKER_COLORS, key=lambda n: sum((a - b) ** 2 for a, b in zip(MARKER_COLORS[n], rgb)))


class OtioExporter(Exporter):
    name = "otio"
    description = "OpenTimelineIO timeline: opens in Kdenlive 25.04+ (File > Import > OpenTimelineIO) and DaVinci Resolve."
    suffix = ".otio"
    label = "OpenTimelineIO (Kdenlive, DaVinci Resolve)"

    def unavailable(self) -> str | None:
        try:
            import opentimelineio  # noqa: F401
        except ImportError:
            return ("OpenTimelineIO is not installed (it has no ready-made package for Intel Macs). "
                    "Try: uv pip install opentimelineio")
        return None

    def write(self, edit: EditList, path: Path) -> list[str]:
        import opentimelineio as otio

        fps = float(edit.fps)
        rt = lambda frames: otio.opentime.RationalTime(frames, fps)
        span = lambda start, frames: otio.opentime.TimeRange(rt(start), rt(frames))
        colors: dict[str, str] = {}  # placeholder name -> its color; Kdenlive makes one color clip per name

        def generator(cut: Cut):
            color = cut.color if cut.color and _rgb(cut.color) else PLACEHOLDER_GRAY
            name, n = cut.name or "placeholder", 2
            while colors.setdefault(name, color) != color:
                name, n = f"{cut.name} ({n})", n + 1
            r, g, b = _rgb(color) or (128, 128, 128)
            # Kdenlive's own generator kind and parameters; other editors show it as missing media.
            return otio.schema.GeneratorReference(name=name, generator_kind="kdenlive:SolidColor",
                                                  available_range=span(0, edit.frames),
                                                  parameters={"kdenlive": {"color": f"0x{r:02x}{g:02x}{b:02x}ff"}})

        def clip(cut: Cut):
            if cut.source is None:
                ref = generator(cut)
            else:  # a plain path: Kdenlive reads target_url as a file name, not a URL
                ref = otio.schema.ExternalReference(target_url=cut.source.as_posix())
            c = otio.schema.Clip(name=cut.name or (cut.source.name if cut.source else ""), media_reference=ref,
                                 source_range=span(cut.in_frame, cut.frames))
            if abs(cut.rate - 1.0) > 1e-4:
                c.effects.append(otio.schema.LinearTimeWarp(name="Speed", time_scalar=cut.rate))
            return c

        def track(t: Track):
            kind = otio.schema.TrackKind.Video if t.kind == "video" else otio.schema.TrackKind.Audio
            out = otio.schema.Track(name=t.name, kind=kind)
            at = 0
            for cut in sorted(t.cuts, key=lambda c: c.start):
                if cut.start > at:
                    out.append(otio.schema.Gap(source_range=span(0, cut.start - at)))
                elif cut.dissolve and len(out) and isinstance(out[-1], otio.schema.Clip):
                    # The new shot fades in from the cut, over the old one's footage carrying on underneath.
                    out.append(otio.schema.Transition(name="Dissolve",
                                                      transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
                                                      in_offset=rt(0), out_offset=rt(cut.dissolve)))
                out.append(clip(cut))
                at = cut.end
            return out

        tl = otio.schema.Timeline(name=edit.name)
        tl.metadata["ezmvm"] = {"width": edit.width, "height": edit.height, "fps": edit.fps}
        for t in [*edit.video, *edit.audio]:
            tl.tracks.append(track(t))
        for m in edit.markers:
            tl.tracks.markers.append(otio.schema.Marker(name=m.name, comment=m.name, marked_range=span(m.frame, 1),
                                                        color=marker_color(m.color)))
        path.parent.mkdir(parents=True, exist_ok=True)
        otio.adapters.write_to_file(tl, str(path), adapter_name="otio_json")

        notes = []
        if any(abs(c.rate - 1.0) > 1e-3 for t in edit.video for c in t.cuts):
            notes.append("Clip speeds (beat sync) are in the file, but Kdenlive plays every clip at normal speed.")
        if any(c.source is None for t in edit.video for c in t.cuts):
            notes.append("Placeholder slots are color clips in Kdenlive; other editors show them as missing media.")
        notes.append("Kdenlive takes the project's frame size from the footage: check Project > Project Settings "
                     f"is {edit.width}x{edit.height}.")
        return notes


def register(registry: Registry) -> None:
    registry.register(OtioExporter)

"""Built-in layouts: how the frame is split between sources."""

from __future__ import annotations

from ezmvm.plugins import Layout, Panel, Registry


def _thirds(width: int) -> tuple[int, int]:
    """Side and centre column widths (even numbers that add up to the full width)."""
    side = (width // 3) // 2 * 2
    return side, width - 2 * side


class Single(Layout):
    name = "single"
    description = "One source fills the frame."
    slots = ["main"]

    def panels(self, width, height):
        return [Panel(0, 0, width, height, 0)]


class Triptych(Layout):
    name = "triptych"
    description = "Three columns, a different source in each (great for vertical clips)."
    slots = ["left", "center", "right"]

    def panels(self, width, height):
        side, center = _thirds(width)
        return [Panel(0, 0, side, height, 0), Panel(side, 0, center, height, 1),
                Panel(side + center, 0, side, height, 2)]


class TriptychMirror(Layout):
    name = "triptych_mirror"
    description = "Three columns: one source in the centre, another mirrored on both sides."
    slots = ["center", "sides"]

    def panels(self, width, height):
        side, center = _thirds(width)
        return [Panel(0, 0, side, height, 1, hflip=True), Panel(side, 0, center, height, 0),
                Panel(side + center, 0, side, height, 1)]


class TriptychRepeat(Layout):
    name = "triptych_repeat"
    description = "Three columns showing the same source, outer ones mirrored."
    slots = ["main"]

    def panels(self, width, height):
        side, center = _thirds(width)
        return [Panel(0, 0, side, height, 0, hflip=True), Panel(side, 0, center, height, 0),
                Panel(side + center, 0, side, height, 0, hflip=True)]


def _half(width: int) -> int:
    return (width // 2) // 2 * 2


class SplitVertical(Layout):
    name = "split"
    description = "Two side-by-side halves, a different source in each."
    slots = ["left", "right"]

    def panels(self, width, height):
        half = _half(width)
        return [Panel(0, 0, half, height, 0), Panel(half, 0, width - half, height, 1)]


class SplitMirror(Layout):
    name = "split_mirror"
    description = "Two side-by-side halves showing the same source, the right one mirrored."
    slots = ["main"]

    def panels(self, width, height):
        half = _half(width)
        return [Panel(0, 0, half, height, 0), Panel(half, 0, width - half, height, 0, hflip=True)]


# The wide clip is centred in the 2/3 it shows. At 16:9 that's the same picture as a full-frame background
# shifted to centre on the uncovered 2/3, and it keeps every move between layouts smooth: the
# transitions resize panels around their centres, so a followed clip never jumps.
class WideLeft(Layout):
    name = "wide_left"
    description = "A wide 2/3 panel on the left (widescreen clip, centred) and a 1/3 one on the right (vertical clip)."
    slots = ["wide", "narrow"]

    def panels(self, width, height):
        side, _ = _thirds(width)  # same edges as the triptych's columns, so transitions line up
        return [Panel(0, 0, width - side, height, 0), Panel(width - side, 0, side, height, 1)]


class WideRight(Layout):
    name = "wide_right"
    description = "A 1/3 panel on the left (vertical clip) and a wide 2/3 one on the right (widescreen clip, centred)."
    slots = ["narrow", "wide"]

    def panels(self, width, height):
        side, _ = _thirds(width)
        return [Panel(0, 0, side, height, 0), Panel(side, 0, width - side, height, 1)]


def register(registry: Registry) -> None:
    for cls in (Single, Triptych, TriptychMirror, TriptychRepeat, SplitVertical, SplitMirror, WideLeft, WideRight):
        registry.register(cls)

"""Placeholder colors: one per section, shaded per shot and slot so neighbouring color fields differ."""

from __future__ import annotations

import colorsys

# Distinct, readable section colors (used when a section doesn't set one).
SECTION_COLORS = ["#3b6fd8", "#d8553b", "#2f9e6a", "#9b4fd1", "#d1a12f", "#2a9fb0", "#c8487e", "#6b7a2a"]


def shade(hex_color: str, k: int) -> str:
    """Alternate lighter/darker variants of a color so consecutive placeholder shots are distinct."""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return hex_color  # a named FFmpeg color: use as is
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    light = min(0.8, max(0.2, light + (0.12 if k % 2 else -0.06) + 0.04 * ((k // 2) % 3 - 1)))
    r, g, b = colorsys.hls_to_rgb(hue, light, sat)
    return "#{:02x}{:02x}{:02x}".format(*(round(c * 255) for c in (r, g, b)))

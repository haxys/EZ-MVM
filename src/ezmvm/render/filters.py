"""FFmpeg filter snippets and the output format, shared by every render stage."""

from __future__ import annotations

from dataclasses import dataclass

AUDIO_FMT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


def fit_filter(w: int, h: int, fit: str) -> str:
    if fit == "pad":
        return f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    if fit == "crop":
        return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
    raise ValueError("output.fit must be 'crop' or 'pad'")


def scale_filter(w: int, h: int, fps: int, fit: str) -> str:
    if fit == "pad":
        geo = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    elif fit == "crop":
        geo = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    else:
        raise ValueError("output.fit must be 'crop' or 'pad'")
    return f"{geo},setsar=1,fps={fps},format=yuv420p"


@dataclass
class Format:
    width: int
    height: int
    fps: int
    fit: str
    crf: int
    preset: str


def _enable_any(times: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in times)

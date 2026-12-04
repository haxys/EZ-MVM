"""The soundtrack: the song's window, clips' own sound placed on the timeline, and ducking under it."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from ..choreography import Project
from ..effects import audio_segments
from ..media import filter_script_args, probe, run_ffmpeg
from ..plugins import TimeMap
from ..song import audio_window
from ..timeline import Timeline
from .filters import AUDIO_FMT

log = logging.getLogger(__name__)

MIN_FADE = 0.015   # every clip sound fades in and out at least this much, so hard cuts don't click
DUCK_RAMP = 0.25   # seconds the music takes to dip under (and come back from) a clip's sound


@dataclass
class ClipSound:
    """One slot's own sound, placed on the output timeline."""

    path: Path
    at: float          # output time at which the shot (and its sound) starts
    start: float       # in-point in the clip
    length: float      # output seconds, including the outgoing transition
    rate: float        # beat-sync speed; the sound is time-stretched to match (pitch unchanged)
    volume: float
    fade_in: float     # matches the incoming transition
    fade_out: float    # matches the outgoing transition
    time_map: TimeMap | None = None  # speed ramp: the sound follows it (pitch kept)


def clip_sounds(tl: Timeline) -> list[ClipSound]:
    """Every slot that plays its clip's sound. Clips without an audio stream are skipped."""
    out: list[ClipSound] = []
    playing: dict[int, int] = {}  # slot index in the previous shot -> its sound in `out`
    for k, shot in enumerate(tl.shots):
        length = shot.length
        prev = tl.shots[k - 1].transition_duration if k else 0.0
        now: dict[int, int] = {}
        for j, slot in enumerate(shot.slots):
            if not slot.audio or slot.clip is None or slot.volume <= 0:
                continue
            if not probe(slot.clip).has_audio:
                log.warning("%s has no sound; ignoring 'play clip sound' for shot %d", slot.clip.name, k + 1)
                continue
            fade_out = min(max(shot.transition_duration, MIN_FADE), length / 2)
            n = playing.get(slot.follows) if slot.follows is not None else None
            if n is not None and abs(out[n].volume - slot.volume) < 1e-6:
                # A followed slot keeps playing the same sound: extend it instead of crossfading it with itself.
                s = out[n]
                out[n] = ClipSound(s.path, s.at, s.start, shot.start - s.at + length, s.rate, s.volume,
                                   s.fade_in, fade_out, s.time_map)  # a time map runs on at its last speed
                now[j] = n
                continue
            now[j] = len(out)
            out.append(ClipSound(slot.clip, shot.start, slot.start, length, slot.rate or 1.0, slot.volume,
                                 min(max(prev, MIN_FADE), length / 2), fade_out, slot.time_map))
        playing = now
    return out


def duck_intervals(sounds: list[ClipSound], ramp: float = DUCK_RAMP) -> list[tuple[float, float]]:
    """Output-time spans with clip sound, merged where the music wouldn't have time to come back up."""
    spans = sorted((s.at, s.at + s.length) for s in sounds)
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a - merged[-1][1] < 2 * ramp:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def duck_expr(spans: list[tuple[float, float]], level: float, ramp: float = DUCK_RAMP) -> str:
    """A `volume` expression that dips the music to `level` over each span, ramping in and out."""
    r = f"{ramp:.3f}"
    terms = [f"clip(min((t-{a - ramp:.3f})/{r},({b + ramp:.3f}-t)/{r}),0,1)" for a, b in spans]
    return f"1-{1 - level:.4f}*min(1,{'+'.join(terms)})"


def audio_graph(p: Project, tl: Timeline, inputs: list[list[str]], graph: list[str], out: str) -> None:
    """Append the song (and any clip sound mixed over it) to an FFmpeg graph, ending in [out]."""
    audio_path, a_start, a_dur = audio_window(p)
    a_idx = len(inputs)
    inputs.append(["-ss", f"{a_start:.3f}", "-t", f"{a_dur:.3f}", "-i", str(audio_path)])
    fade = min(p.audio.fade_out, a_dur / 2)
    afade = f",afade=t=out:st={a_dur - fade:.3f}:d={fade:.3f}" if fade > 0 else ""
    sounds = clip_sounds(tl)
    music = out if not sounds else f"{out}_music"
    duck = ""
    if sounds and p.audio.duck < 1:
        duck = f",volume='{duck_expr(duck_intervals(sounds), p.audio.duck)}':eval=frame"
    graph.append(f"[{a_idx}:a]{AUDIO_FMT},atrim=duration={a_dur:.3f},asetpts=PTS-STARTPTS{afade}{duck}[{music}]")
    if not sounds:
        return
    labels = []
    for n, s in enumerate(sounds):
        idx = len(inputs)
        label = f"{out}_c{n}"
        if s.time_map is not None:
            # Speed ramp: each part of the sound is stretched like the footage, so an impact lands on the beat.
            inputs.append(["-ss", f"{s.time_map.start:.3f}", "-t", f"{s.time_map.span(s.length) + 0.1:.3f}",
                           "-i", str(s.path)])
            graph.append(audio_segments(s.time_map, s.length, f"{idx}:a", f"{label}_r", AUDIO_FMT))
            head = f"[{label}_r]"
        else:
            inputs.append(["-ss", f"{s.start:.3f}", "-t", f"{s.rate * s.length + 0.1:.3f}", "-i", str(s.path)])
            # atempo keeps pitch while matching the footage's beat-sync speed (at most a few percent).
            tempo = f",atempo={s.rate:.5f}" if abs(s.rate - 1.0) > 1e-4 else ""
            head = f"[{idx}:a]{AUDIO_FMT},asetpts=PTS-STARTPTS{tempo},"
        graph.append(
            f"{head}apad,atrim=duration={s.length:.3f},"
            f"afade=t=in:d={s.fade_in:.3f}:curve=qsin,"
            f"afade=t=out:st={s.length - s.fade_out:.3f}:d={s.fade_out:.3f}:curve=qsin,"
            f"volume={s.volume:.3f},adelay=delays={round(s.at * 1000)}:all=1[{label}]")
        labels.append(label)
    streams = "".join(f"[{x}]" for x in [music, *labels])
    graph.append(f"{streams}amix=inputs={len(labels) + 1}:duration=first:dropout_transition=0:normalize=0[{out}]")


def preview_mix(project: Project, tl: Timeline, out_path: Path, cancel: threading.Event | None = None) -> Path:
    """Render only the soundtrack (song + clip sound) to a WAV file, for the editor's playback."""
    inputs: list[list[str]] = []
    graph: list[str] = []
    audio_graph(project, tl, inputs, graph, "mix")
    out_path = Path(out_path)
    script = out_path.with_suffix(".graph.txt")
    script.write_text(";\n".join(graph), encoding="utf-8")
    args = [a for inp in inputs for a in inp]
    args += [*filter_script_args(script.name), "-map", "[mix]", "-c:a", "pcm_s16le", out_path.name]
    run_ffmpeg(args, cwd=out_path.parent, expected_duration=tl.duration, cancel=cancel)
    return out_path

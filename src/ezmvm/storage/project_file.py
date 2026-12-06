"""Project files: TOML on disk <-> the choreography model.

Reading checks every table and key (a typo is an error, not a silently ignored setting) and upgrades older
files (`migrate`). Writing leaves out empty and default settings so saved files stay short and readable.
"""

from __future__ import annotations

import sys
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib
import tomli_w

from ..choreography.model import (AnimaticSettings, AudioSettings, BeatSettings, Clip, ClipSyncSettings,
                                  CreditsSettings, EffectSpec, IntroSettings, OutputSettings, OverlaySpec,
                                  Pattern, PatternStep, Project, SectionSpec, SectionVariety, SequencerSettings,
                                  ShotSpec, SlotSpec, TransitionSettings, VarietySettings)

__all__ = ["TEMPLATE", "load_project", "migrate", "parse_project", "project_from_dict", "project_to_dict",
           "save_project", "tomllib"]


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """Upgrade an older file's tables to the current layout (a new dict; `data` is left alone)."""
    data = dict(data)
    sync_raw = dict(data.get("clip_sync", {}))
    if "beats_per_bar" in sync_raw:  # older files: bar length lived here; it is now beats.time_signature
        bpb = sync_raw.pop("beats_per_bar")
        beats_raw = dict(data.get("beats", {}))
        if "time_signature" not in beats_raw:  # 0 ("all beats alike") = one beat per bar
            beats_raw["time_signature"] = f"{int(bpb) or 1}/4"
        data["clip_sync"], data["beats"] = sync_raw, beats_raw
    trans_raw = data.get("transitions", {})
    if trans_raw and "unit" not in trans_raw and ({"duration", "layout_change_duration"} & set(trans_raw)):
        data["transitions"] = {**trans_raw, "unit": "seconds"}  # older files set lengths in seconds
    return data


def project_from_dict(data: dict[str, Any], base_dir: Path | None = None) -> Project:
    """Build a Project from a parsed project file, upgrading older files on the way (see `migrate`)."""
    def build(dc, raw):
        known = {f.name for f in fields(dc)}
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"Unknown setting(s) in [{dc.__name__}]: {', '.join(sorted(unknown))}")
        return dc(**raw)

    def build_effects(raw):
        if raw is None:
            return None
        out = []
        for e in raw:
            e = dict(e)
            if "type" not in e:
                raise ValueError("Every effect needs a 'type', e.g. { type = \"pulse\" }")
            out.append(EffectSpec(type=e.pop("type"), options=e))
        return out

    def build_shot(raw):
        raw = dict(raw)
        slots = [build(SlotSpec, sl) for sl in raw.pop("slots", [])]
        return build(ShotSpec, {**raw, "slots": slots, "effects": build_effects(raw.pop("effects", None))})

    def build_section(raw):
        raw = dict(raw)
        shots = [build_shot(sh) for sh in raw.pop("shots", [])]
        variety = build(SectionVariety, raw.pop("variety")) if raw.get("variety") is not None else None
        return build(SectionSpec, {**raw, "shots": shots, "effects": build_effects(raw.pop("effects", None)),
                                   "variety": variety})

    def build_pattern(raw):
        raw = dict(raw)
        steps = [build(PatternStep, st) for st in raw.pop("steps", [])]
        return build(Pattern, {**raw, "steps": steps})

    data = migrate(data)

    overlays = []
    for raw in data.get("overlays", []):
        raw = dict(raw)
        overlays.append(OverlaySpec(type=raw.pop("type"), options=raw))
    unknown = set(data) - {"audio", "clips", "output", "beats", "transitions", "sequencer", "variety", "patterns", "intro",
                           "overlays", "credits", "sections", "animatic", "clip_sync"}
    if unknown:
        raise ValueError(f"Unknown section(s): {', '.join(sorted(unknown))}")
    return Project(
        audio=build(AudioSettings, data.get("audio", {})),
        clips=[build(Clip, c) for c in data.get("clips", [])],
        output=build(OutputSettings, data.get("output", {})),
        beats=build(BeatSettings, data.get("beats", {})),
        transitions=build(TransitionSettings, data.get("transitions", {})),
        sequencer=build(SequencerSettings, data.get("sequencer", {})),
        variety=build(VarietySettings, data.get("variety", {})),
        patterns=[build_pattern(pt) for pt in data.get("patterns", [])],
        intro=build(IntroSettings, data["intro"]) if data.get("intro") else None,
        overlays=overlays,
        credits=build(CreditsSettings, data["credits"]) if data.get("credits") else None,
        sections=[build_section(sec) for sec in data.get("sections", [])],
        animatic=build(AnimaticSettings, data.get("animatic", {})),
        clip_sync=build(ClipSyncSettings, data.get("clip_sync", {})),
        base_dir=base_dir or Path.cwd(),
    )


def project_to_dict(project: Project) -> dict[str, Any]:
    """The project as a project file's tables: defaults and empty settings left out."""
    def prune(v):
        if hasattr(v, "item") and not isinstance(v, (list, dict, str)):  # numpy scalar -> Python
            v = v.item()
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                x = prune(x)
                if x is None or x == {} or (x == [] and k not in ("pool", "layout_change", "effects")):
                    continue
                out[k] = x
            return out
        if isinstance(v, list):
            return [prune(x) for x in v]
        return v

    def flat_effects(d):
        if isinstance(d.get("effects"), list):  # {type, options = {...}} -> {type, ...options}
            d["effects"] = [{"type": e["type"], **e.get("options", {})} for e in d["effects"]]
        for sh in d.get("shots", []):
            flat_effects(sh)
        return d

    def clean(obj):
        return flat_effects(prune(asdict(obj)))

    out: dict[str, Any] = {
        "audio": clean(project.audio),
        "output": clean(project.output),
        "beats": clean(project.beats),
        "transitions": clean(project.transitions),
        "sequencer": clean(project.sequencer),
        "variety": clean(project.variety),
    }
    if out["beats"].get("grid") == "detected":  # the default; files written before steady grids stay the same
        del out["beats"]["grid"]
    if project.patterns:
        out["patterns"] = [clean(pt) for pt in project.patterns]
    if project.intro:
        out["intro"] = clean(project.intro)
    if project.credits:
        out["credits"] = clean(project.credits)
    if project.overlays:
        out["overlays"] = [{"type": o.type, **o.options} for o in project.overlays]
    if project.animatic != AnimaticSettings():
        out["animatic"] = clean(project.animatic)
    if project.clip_sync != ClipSyncSettings():
        out["clip_sync"] = clean(project.clip_sync)
    if project.sections:
        out["sections"] = [clean(sec) for sec in project.sections]
    out["clips"] = [clean(c) for c in project.clips]
    return out


def parse_project(text: str, base_dir: Path | None = None) -> Project:
    """A Project from the text of a project file."""
    return project_from_dict(tomllib.loads(text), base_dir)


def load_project(path: str | Path) -> Project:
    """Read a project file. Relative paths in it resolve against its folder."""
    path = Path(path)
    with path.open("rb") as fh:
        return project_from_dict(tomllib.load(fh), base_dir=path.resolve().parent)


def save_project(project: Project, path: str | Path) -> None:
    """Write the project to `path`; its relative paths now resolve against that file's folder."""
    path = Path(path)
    path.write_bytes(tomli_w.dumps(project_to_dict(project)).encode("utf-8"))
    project.base_dir = path.resolve().parent


TEMPLATE = """\
# EZ Music Video Maker project file. Relative paths are relative to this file.

[audio]
path = "song.mp3"
start = 0.0          # trim the song: start time in seconds
# end = 180.0        # optional end time
fade_out = 2.0
# duck = 0.5         # music level while a slot plays its clip's own sound (slot: audio = true)

[output]
path = "my_video.mp4"
width = 1920
height = 1080
fps = 30
fit = "crop"         # "crop" to fill the frame, or "pad" to letterbox

[beats]
detector = "spectral"  # run `ezmvm plugins` to list detectors
every = 4              # cut every N beats
min_shot = 0.75
time_signature = "4/4" # beats per bar: "3/4" for a waltz, "6/8" counts two beats of three eighths
# subdivision = 2      # timeline grid: 2 = half beats, 4 = quarter beats (3 = thirds, for 6/8)
# key_beats = [1.32]   # where beats really land: the first is beat 1 of bar 1; later ones re-align the grid
# grid = "steady"      # evenly spaced beats from the key beats (for a quiet or syncopated beat); default "detected"
# bpm = 112.5          # the tempo a steady grid runs at (default: fitted from the detected beats)

[transitions]
pool = ["fade", "cut", "slideleft"]  # run `ezmvm plugins` to list transitions
mode = "cycle"                       # or "random"
unit = "beats"                       # each transition lasts its own beats at the song's tempo; or "seconds":
# duration = 0.3                     # seconds, with unit = "seconds"

[sequencer]
name = "sequential"  # clip order when [variety] clips is off; or "random"
seed = 0             # change to reshuffle everything [variety] picks

[variety]
clips = true         # spread shots across source videos
transitions = false  # random transitions from the pool instead of cycling
lengths = false      # mix shot lengths inside each phrase (2+1+1, 4, 2+2...)
syncopation = false  # occasional cuts half a beat early; 3+3+2 rhythms
layouts = false      # fill gaps with patterns (layouts + carried-over clips); `ezmvm patterns` lists them
swing = false        # swung off-beat cuts (swing_amount = 0.62)
wild = false         # Wild Card: everything above but swing on, whatever it says

[[clips]]
path = "clips/clip1.mp4"

[[clips]]
path = "clips/clip2.mp4"
start = 5.0
end = 60.0

# Choreography (optional): split the song into sections with their own tempo, pacing and
# layout, and place shots by hand. Preview it with `ezmvm animatic` before you have any footage.
# See docs/examples/projects/choreography.toml for a full example.
#
# [[sections]]
# name = "Verse"
# start = 0.0
# bpm = 120                 # optional: fixed tempo instead of detected beats
# every = 4
# layout = "single"         # single, triptych, triptych_mirror, triptych_repeat, split, split_mirror, wide_left, wide_right
#
#   [[sections.shots]]
#   beats = 4
#   layout = "triptych"
#   slots = [{ label = "tiktok A" }, { label = "tiktok B" }, { label = "tiktok C" }]
#   transition = "fadewhite"
#
#   [[sections.shots]]
#   beats = 3.5             # fractions cut on a half or quarter beat
#   slots = [{ clip = "clips/jump.mp4" }]
#   effects = [{ type = "speed_ramp", fast = 2.0, slow = 0.4 }]  # fast into a beat, slow-mo after
#
# [[sections]]
# name = "Chorus"
# start = 32.0
# every = 2
# time_signature = "3/4"   # optional: this section's own meter
# layout = "triptych_mirror"
# effects = [{ type = "pulse", on = "major" }]  # frame "jumps" with the beat
# (also beat_pop and beat_shake; `ezmvm effects` lists every effect and its options)

# Optional extras, uncomment to use:
# [intro]
# path = "intro.mp4"   # a clip, or a logo image (PNG/SVG, transparency kept) for a logo opener:
# duration = 3.0       # logo opener: fades in from black, holds, fades to black; this long in all
# fade = 1.0           # logo opener: seconds of fade in, and of fade out
# scale = 0.5          # logo opener: the logo fits in this fraction of the frame
# background = "black" # logo opener: color behind the logo
#
# [[overlays]]
# type = "watermark"
# path = "logo.png"         # PNG or SVG keep their transparency
# position = "bottom-right" # or bottom-left, top-right, top-left, center
# opacity = 0.6
# scale = 0.12
#
# [credits]
# lines = ["Song: Artist - Title", "Footage: Show Name", "Edited by: You"]
# duration = 0.0       # 0 = auto: scroll at a comfortable reading speed
# scroll = true        # false = one static card
# placement = "append" # or "overlap" to roll over the video's last seconds
# dim = 0.6            # overlap: darken the footage behind the text
# background = "black" # appended credits: a color or an image file
"""

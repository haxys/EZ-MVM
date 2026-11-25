"""Project file model. A project is a TOML file; every section maps to one dataclass here."""

from __future__ import annotations

import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib
import tomli_w


@dataclass
class OutputSettings:
    path: str = "output.mp4"
    width: int = 1920
    height: int = 1080
    fps: int = 30
    fit: str = "crop"          # "crop" fills the frame, "pad" letterboxes
    crf: int = 20              # x264 quality, lower is better
    preset: str = "medium"     # x264 speed/size trade-off


@dataclass
class AudioSettings:
    path: str = ""
    start: float = 0.0
    end: float | None = None   # None = to the end of the song
    fade_out: float = 2.0


@dataclass
class BeatSettings:
    detector: str = "spectral"
    every: int = 4             # cut every N beats
    offset: int = 0            # skip this many beats before the first cut
    min_shot: float = 0.75     # never cut faster than this (seconds)
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class TransitionSettings:
    pool: list[str] = field(default_factory=lambda: ["fade"])
    mode: str = "cycle"        # "cycle" through the pool or pick "random"ly
    duration: float = 0.3
    seed: int | None = None


@dataclass
class SequencerSettings:
    name: str = "sequential"
    seed: int | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class Clip:
    path: str
    start: float = 0.0
    end: float | None = None


@dataclass
class IntroSettings:
    path: str


@dataclass
class OverlaySpec:
    type: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class CreditsSettings:
    lines: list[str] = field(default_factory=list)
    duration: float = 6.0
    font: str | None = None    # path to a .ttf/.otf; None = a system default
    fontsize: int = 48
    color: str = "white"
    background: str = "black"


@dataclass
class Project:
    audio: AudioSettings = field(default_factory=AudioSettings)
    clips: list[Clip] = field(default_factory=list)
    output: OutputSettings = field(default_factory=OutputSettings)
    beats: BeatSettings = field(default_factory=BeatSettings)
    transitions: TransitionSettings = field(default_factory=TransitionSettings)
    sequencer: SequencerSettings = field(default_factory=SequencerSettings)
    intro: IntroSettings | None = None
    overlays: list[OverlaySpec] = field(default_factory=list)
    credits: CreditsSettings | None = None
    base_dir: Path = field(default_factory=Path.cwd, repr=False, compare=False)

    # ---- paths -------------------------------------------------------------
    def resolve(self, path: str | Path) -> Path:
        """Resolve a path from the project file relative to the project's folder."""
        p = Path(path).expanduser()
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    # ---- (de)serialisation -------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, Any], base_dir: Path | None = None) -> "Project":
        def build(dc, raw):
            known = {f.name for f in fields(dc)}
            unknown = set(raw) - known
            if unknown:
                raise ValueError(f"Unknown setting(s) in [{dc.__name__}]: {', '.join(sorted(unknown))}")
            return dc(**raw)

        overlays = []
        for raw in data.get("overlays", []):
            raw = dict(raw)
            overlays.append(OverlaySpec(type=raw.pop("type"), options=raw))
        unknown = set(data) - {"audio", "clips", "output", "beats", "transitions", "sequencer", "intro",
                               "overlays", "credits"}
        if unknown:
            raise ValueError(f"Unknown section(s): {', '.join(sorted(unknown))}")
        return cls(
            audio=build(AudioSettings, data.get("audio", {})),
            clips=[build(Clip, c) for c in data.get("clips", [])],
            output=build(OutputSettings, data.get("output", {})),
            beats=build(BeatSettings, data.get("beats", {})),
            transitions=build(TransitionSettings, data.get("transitions", {})),
            sequencer=build(SequencerSettings, data.get("sequencer", {})),
            intro=build(IntroSettings, data["intro"]) if data.get("intro") else None,
            overlays=overlays,
            credits=build(CreditsSettings, data["credits"]) if data.get("credits") else None,
            base_dir=base_dir or Path.cwd(),
        )

    def to_dict(self) -> dict[str, Any]:
        def clean(obj):
            return {k: v for k, v in asdict(obj).items() if v is not None and v != {}}

        out: dict[str, Any] = {
            "audio": clean(self.audio),
            "output": clean(self.output),
            "beats": clean(self.beats),
            "transitions": clean(self.transitions),
            "sequencer": clean(self.sequencer),
        }
        if self.intro:
            out["intro"] = clean(self.intro)
        if self.credits:
            out["credits"] = clean(self.credits)
        if self.overlays:
            out["overlays"] = [{"type": o.type, **o.options} for o in self.overlays]
        out["clips"] = [clean(c) for c in self.clips]
        return out

    @classmethod
    def load(cls, path: str | Path) -> "Project":
        path = Path(path)
        with path.open("rb") as fh:
            return cls.from_dict(tomllib.load(fh), base_dir=path.resolve().parent)

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.write_bytes(tomli_w.dumps(self.to_dict()).encode("utf-8"))
        self.base_dir = path.resolve().parent

    def validate(self) -> list[str]:
        """Return a list of human-readable problems (empty if the project looks renderable)."""
        problems = []
        if not self.audio.path:
            problems.append("No audio track set.")
        elif not self.resolve(self.audio.path).exists():
            problems.append(f"Audio file not found: {self.audio.path}")
        if not self.clips:
            problems.append("Add at least one video clip.")
        for c in self.clips:
            if not self.resolve(c.path).exists():
                problems.append(f"Clip not found: {c.path}")
        if self.intro and not self.resolve(self.intro.path).exists():
            problems.append(f"Intro clip not found: {self.intro.path}")
        if self.output.width % 2 or self.output.height % 2:
            problems.append("Output width and height must be even numbers.")
        if self.beats.every < 1:
            problems.append("beats.every must be at least 1.")
        return problems


TEMPLATE = """\
# EZ Music Video Maker project file. Relative paths are relative to this file.

[audio]
path = "song.mp3"
start = 0.0          # trim the song: start time in seconds
# end = 180.0        # optional end time
fade_out = 2.0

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

[transitions]
pool = ["fade", "cut", "slideleft"]  # run `ezmvm plugins` to list transitions
mode = "cycle"                       # or "random"
duration = 0.3

[sequencer]
name = "sequential"  # or "random"

[[clips]]
path = "clips/clip1.mp4"

[[clips]]
path = "clips/clip2.mp4"
start = 5.0
end = 60.0

# Optional extras, uncomment to use:
# [intro]
# path = "intro.mp4"
#
# [[overlays]]
# type = "watermark"
# path = "logo.png"
# position = "bottom-right"
# opacity = 0.6
# scale = 0.12
#
# [credits]
# duration = 6.0
# lines = ["Song: Artist - Title", "Footage: Show Name", "Edited by: You"]
"""

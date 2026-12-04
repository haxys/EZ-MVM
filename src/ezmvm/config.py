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
    # Music level (0..1) while a slot plays its clip's own sound; 1 leaves the music alone.
    duck: float = 1.0


@dataclass
class BeatSettings:
    detector: str = "spectral"
    every: int = 4             # cut every N beats
    offset: int = 0            # skip this many beats before the first cut
    min_shot: float = 0.75     # never cut faster than this (seconds)
    options: dict[str, Any] = field(default_factory=dict)
    # Beats per bar and how a beat divides: "4/4", "3/4", "6/8"... Bars count from each section's first beat.
    time_signature: str = "4/4"
    subdivision: int = 1       # timeline grid: 1 = beats, 2 = half beats, 3 = thirds, 4 = quarter beats


@dataclass
class TransitionSettings:
    pool: list[str] = field(default_factory=lambda: ["fade"])
    mode: str = "cycle"        # "cycle" through the pool or pick "random"ly
    duration: float = 0.3
    seed: int | None = None
    # Transitions to use where the layout changes (e.g. triptych -> single). Leave unset for
    # automatic picks (center_expand, columns_in, squeeze_in, split_open...); set to [] to use `pool` instead.
    layout_change: list[str] | None = None
    layout_change_duration: float = 0.6


@dataclass
class PatternStep:
    """One shot of a pattern: how long it lasts, its layout, and which clip role plays in each slot.

    `roles` names a clip per slot, in the layout's slot order. A role that was on screen in the step
    before carries over (the same clip keeps playing, even if it moves to another panel); a new role is a
    new clip. Leave roles out (or use "") for new clips everywhere.
    """

    layout: str
    bars: float = 1.0                       # in bars of the section's time signature; 0.5 = half a bar
    roles: list[str] = field(default_factory=list)
    transition: str | None = None           # into the next step (default: chosen as for any shot)


@dataclass
class Pattern:
    """A reusable little edit, 1-4 bars long, that auto-fill can drop into a gap (see ezmvm/patterns.py)."""

    name: str
    steps: list[PatternStep]
    description: str = ""
    weight: float = 1.0                     # how often auto-fill picks it, relative to other patterns


@dataclass
class VarietySettings:
    """Ways auto-fill can vary what it generates. Clips you place and shots you pin never change.

    Each toggle works on its own; `wild` turns every one of them on (except `swing`, which belongs to the
    song's feel) without changing their saved values,
    so switching Wild Card off brings back exactly the toggles you had. All picks come from
    `sequencer.seed` and are made per section, so the same seed gives the same video.
    """

    wild: bool = False
    clips: bool = True          # spread shots across source videos (the "varied" clip order)
    transitions: bool = False   # pick transitions from the pool at random instead of cycling through it
    lengths: bool = False       # mix shot lengths inside each phrase (e.g. 2+1+1, 4, 2+2 beats)
    syncopation: bool = False   # now and then cut half a beat early, or play a 3+3+2 rhythm across a bar
    swing: bool = False         # push cuts on the off-beat later, like swung eighths
    swing_amount: float = 0.62  # where a swung off-beat cut lands in its beat (0.5 straight, 0.67 triplet)
    layouts: bool = False       # fill gaps with patterns: layouts and carried-over clips, not one layout
    patterns: list[str] | None = None  # patterns auto-fill may use (default: all of them)


# What Wild Card turns on. Not swing: that is the song's (or section's) feel, not a creative variation.
VARIETY_TOGGLES = ("clips", "transitions", "lengths", "syncopation", "layouts")

# (setting, checkbox text, tooltip) for each [variety] toggle; for the GUI's Settings tab and section panel.
VARIETY_LABELS = (
    ("clips", "Varied clips", "Spread shots across source videos: never the same video twice in a row, every "
                              "clip used before one repeats."),
    ("transitions", "Mix transitions", "Pick each transition at random from the ticked ones instead of cycling."),
    ("lengths", "Mixed shot lengths", "Split bars into shots of different lengths (2+1+1, 4, 2+2...). Every bar "
                                      "line still cuts; Shortest shot still applies."),
    ("syncopation", "Syncopation", "Now and then cut half a beat before the bar line, or play a 3+3+2 rhythm "
                                   "across a bar. Phrase lines (every 4th) stay on the beat."),
    ("layouts", "Varied layouts", "Fill gaps with patterns: changing layouts, clips that carry over between "
                                  "shots (a vertical clip holding the centre while others drop in at the sides)."),
    ("swing", "Swing", "Off-beat cuts land late, like swung eighths. Needs off-beat cuts (Syncopation) to show."),
)


@dataclass
class SectionVariety:
    """A section's own variety settings; anything left unset follows the project's [variety]."""

    wild: bool | None = None
    clips: bool | None = None
    transitions: bool | None = None
    lengths: bool | None = None
    syncopation: bool | None = None
    swing: bool | None = None
    swing_amount: float | None = None
    layouts: bool | None = None
    patterns: list[str] | None = None


@dataclass
class SequencerSettings:
    name: str = "sequential"   # clip order used when [variety] clips is off
    seed: int | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class Clip:
    path: str
    start: float = 0.0
    end: float | None = None
    # Visual beats: moments in the clip (seconds into the file) that should land on a music beat,
    # e.g. a footstep, a punch, a door slam. Marked in the app or suggested by a visual beat detector.
    beats: list[float] = field(default_factory=list)

    def parts(self, cuts: list[float], paths: list[str]) -> list[Clip]:
        """The clips this one becomes when its file is cut at `cuts` into the files `paths` (in order).

        Marked beats move to the part they fall in, shifted to its own clock. A trim point is kept by the part
        it falls in; the other parts are untrimmed.
        """
        bounds = [0.0, *sorted(cuts), None]
        if len(paths) != len(bounds) - 1:
            raise ValueError(f"{len(cuts)} cut(s) make {len(bounds) - 1} parts, not {len(paths)}")
        out = []
        for k, path in enumerate(paths):
            lo, hi = bounds[k], bounds[k + 1]

            def inside(t: float, lo=lo, hi=hi) -> bool:
                return t >= lo and (hi is None or t < hi)
            start = round(self.start - lo, 3) if self.start > lo and inside(self.start) else 0.0
            end = round(self.end - lo, 3) if self.end is not None and self.end > lo and inside(self.end) else None
            beats = [round(b - lo, 3) for b in self.beats if inside(b)]
            out.append(Clip(path, start, end, beats))
        return out


@dataclass
class ClipSyncSettings:
    """How clips with visual beats are lined up with the music (see ezmvm/clipsync.py)."""

    enabled: bool = True
    max_speed: float = 0.1     # largest speed change allowed to land a second beat (0.1 = 90%..110%)
    tolerance: float = 0.06    # a visual beat this close (seconds) to a music beat counts as on the beat
    half_beats: bool = True    # also accept the off-beat halfway between two beats (at half credit)
    max_shift: float = 2.0     # how far (seconds) sync may move a slot's in-point from where it was
    # Major beats (the first of each bar) come from beats.time_signature (or a section's own).


@dataclass
class IntroSettings:
    path: str
    duration: float = 3.0      # only used for the placeholder when the file is missing (animatics)


# ---------------------------------------------------------------- choreography
@dataclass
class SlotSpec:
    """What fills one slot of a layout: a real clip, or a labelled color-field placeholder."""

    clip: str | None = None
    start: float = 0.0         # in-point within the clip
    label: str | None = None
    color: str | None = None
    sync: bool | None = None   # False: keep this in-point; otherwise line the clip's visual beats up with the music
    audio: bool | None = None  # True: mix the clip's own sound in with the music (off by default)
    volume: float | None = None  # level of the clip's sound when `audio` is on (default 1.0 = as recorded)
    # Name of a slot in the previous shot (e.g. "left") whose clip carries on here, from where it left off,
    # at the same speed. Overrides clip/start/sync. `audio`/`volume` default to that slot's.
    follow: str | None = None


@dataclass
class EffectSpec:
    """A shot effect plugin and its options, e.g. {type = "pulse", on = "major"}."""

    type: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class ShotSpec:
    # Length in beats of the section's grid (default: the section's `every`). Fractions work too:
    # 0.5, 1.25, 2.75... land the cut on a half or quarter beat (thirds in 6/8: 1/3 = 0.3333).
    beats: float | None = None
    layout: str | None = None  # default: the section's layout
    slots: list[SlotSpec] = field(default_factory=list)
    transition: str | None = None           # transition into the next shot
    transition_duration: float | None = None
    label: str | None = None
    effects: list[EffectSpec] | None = None  # None: the section's effects; [] for none


@dataclass
class SectionSpec:
    """A stretch of the song with its own tempo, pacing and look."""

    name: str
    start: float               # seconds from the start of the audio window
    end: float | None = None   # default: the next section's start, or the end of the song
    bpm: float | None = None   # fixed tempo; default: use detected beats
    first_beat: float | None = None  # time of one beat in this section, to phase the bpm grid
    time_signature: str | None = None  # e.g. "3/4" for a waltz bridge (default: beats.time_signature)
    color: str | None = None
    every: int | None = None   # cut every N beats (default: beats.every)
    layout: str = "single"
    transitions: list[str] | None = None    # pool for this section (default: transitions.pool)
    # "alternate": generated shots keep the layout's middle slots playing (they follow) and swap only the
    # outer ones, first one side then the other (left, right, left...). Default transitions: panel_drop.
    pattern: str | None = None
    shots: list[ShotSpec] = field(default_factory=list)  # explicit shots; the rest are generated
    effects: list[EffectSpec] | None = None  # effects for every shot that doesn't set its own
    variety: SectionVariety | None = None    # overrides of the project's [variety] for this section


def effective_variety(project: "Project", spec: SectionSpec | None = None) -> VarietySettings:
    """The variety settings in force for a section: its own overrides over the project's, with Wild Card
    turning every toggle on (without touching the saved values)."""
    v = VarietySettings(**asdict(project.variety))
    own = spec.variety if spec is not None else None
    if own is not None:
        for f in fields(own):
            val = getattr(own, f.name)
            if val is not None:
                setattr(v, f.name, val)
    if v.wild:
        for name in VARIETY_TOGGLES:
            setattr(v, name, True)
    return v


@dataclass
class AnimaticSettings:
    width: int = 640
    height: int = 360
    fps: int = 24
    path: str | None = None    # default: <output>_animatic.mp4
    use_clips: bool = False    # True: show real footage where available; False: color fields only


@dataclass
class OverlaySpec:
    type: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class CreditsSettings:
    lines: list[str] = field(default_factory=list)
    duration: float = 0.0      # seconds; 0 = auto (scrolling: fit the list at a readable speed; static: 6 s)
    font: str | None = None    # path to a .ttf/.otf; None = a system default
    fontsize: int = 48
    color: str = "white"
    background: str = "black"  # a color, or an image file shown behind appended credits
    scroll: bool = True        # roll the lines up the screen; False = one static card
    placement: str = "append"  # "append" after the video, or "overlap" its last seconds
    dim: float = 0.6           # overlap only: how much to darken the footage behind the text (0-1)


CREDITS_PLACEMENTS = ("append", "overlap")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def credits_background_image(project: "Project") -> Path | None:
    """The credits background as an image path, or None when it is a color."""
    bg = project.credits.background if project.credits else ""
    if Path(bg).suffix.lower() in IMAGE_SUFFIXES:
        return project.resolve(bg)
    return None


@dataclass
class Project:
    audio: AudioSettings = field(default_factory=AudioSettings)
    clips: list[Clip] = field(default_factory=list)
    output: OutputSettings = field(default_factory=OutputSettings)
    beats: BeatSettings = field(default_factory=BeatSettings)
    transitions: TransitionSettings = field(default_factory=TransitionSettings)
    sequencer: SequencerSettings = field(default_factory=SequencerSettings)
    variety: VarietySettings = field(default_factory=VarietySettings)
    patterns: list[Pattern] = field(default_factory=list)  # this project's own (and copied-in) patterns
    intro: IntroSettings | None = None
    overlays: list[OverlaySpec] = field(default_factory=list)
    credits: CreditsSettings | None = None
    sections: list[SectionSpec] = field(default_factory=list)
    animatic: AnimaticSettings = field(default_factory=AnimaticSettings)
    clip_sync: ClipSyncSettings = field(default_factory=ClipSyncSettings)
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

        data = dict(data)
        sync_raw = dict(data.get("clip_sync", {}))
        if "beats_per_bar" in sync_raw:  # older files: bar length lived here; it is now beats.time_signature
            bpb = sync_raw.pop("beats_per_bar")
            beats_raw = dict(data.get("beats", {}))
            if "time_signature" not in beats_raw:  # 0 ("all beats alike") = one beat per bar
                beats_raw["time_signature"] = f"{int(bpb) or 1}/4"
            data["clip_sync"], data["beats"] = sync_raw, beats_raw

        overlays = []
        for raw in data.get("overlays", []):
            raw = dict(raw)
            overlays.append(OverlaySpec(type=raw.pop("type"), options=raw))
        unknown = set(data) - {"audio", "clips", "output", "beats", "transitions", "sequencer", "variety", "patterns", "intro",
                               "overlays", "credits", "sections", "animatic", "clip_sync"}
        if unknown:
            raise ValueError(f"Unknown section(s): {', '.join(sorted(unknown))}")
        return cls(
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

    def to_dict(self) -> dict[str, Any]:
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
            "audio": clean(self.audio),
            "output": clean(self.output),
            "beats": clean(self.beats),
            "transitions": clean(self.transitions),
            "sequencer": clean(self.sequencer),
            "variety": clean(self.variety),
        }
        if self.patterns:
            out["patterns"] = [clean(pt) for pt in self.patterns]
        if self.intro:
            out["intro"] = clean(self.intro)
        if self.credits:
            out["credits"] = clean(self.credits)
        if self.overlays:
            out["overlays"] = [{"type": o.type, **o.options} for o in self.overlays]
        if self.animatic != AnimaticSettings():
            out["animatic"] = clean(self.animatic)
        if self.clip_sync != ClipSyncSettings():
            out["clip_sync"] = clean(self.clip_sync)
        if self.sections:
            out["sections"] = [clean(sec) for sec in self.sections]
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

    def has_explicit_footage(self) -> bool:
        return any(sl.clip for sec in self.sections for sh in sec.shots for sl in sh.slots)

    def validate(self, animatic: bool = False) -> list[str]:
        """Return a list of human-readable problems (empty if the project looks renderable).

        Animatics only need the song: missing clips, intro and watermark become placeholders.
        """
        problems = []
        if not self.audio.path:
            problems.append("No audio track set.")
        elif not self.resolve(self.audio.path).exists():
            problems.append(f"Audio file not found: {self.audio.path}")
        if not animatic:
            if not self.clips and not self.has_explicit_footage():
                problems.append("Add at least one video clip.")
            for c in self.clips:
                if not self.resolve(c.path).exists():
                    problems.append(f"Clip not found: {c.path}")
            for sec in self.sections:
                for sh in sec.shots:
                    for sl in sh.slots:
                        if sl.clip and not self.resolve(sl.clip).exists():
                            problems.append(f"Clip not found: {sl.clip} (section '{sec.name}')")
            if self.intro and not self.resolve(self.intro.path).exists():
                problems.append(f"Intro clip not found: {self.intro.path}")
        starts = [sec.start for sec in self.sections]
        if starts != sorted(starts):
            problems.append("Sections must be listed in time order.")
        if self.output.width % 2 or self.output.height % 2:
            problems.append("Output width and height must be even numbers.")
        if self.beats.every < 1:
            problems.append("beats.every must be at least 1.")
        from .grid import SUBDIVISIONS, parse_meter
        for where, ts in [("beats", self.beats.time_signature)] + [
                (f"section '{sec.name}'", sec.time_signature) for sec in self.sections if sec.time_signature]:
            try:
                parse_meter(ts)
            except ValueError as exc:
                problems.append(f"{exc} ({where}).")
        if self.beats.subdivision not in SUBDIVISIONS:
            problems.append("beats.subdivision must be 1, 2, 3 or 4.")
        for sec in self.sections:
            for sh in sec.shots:
                if sh.beats is not None and sh.beats <= 0:
                    problems.append(f"Shot lengths must be more than 0 beats (section '{sec.name}').")
        if not 0 <= self.audio.duck <= 1:
            problems.append("audio.duck must be between 0 and 1.")
        for sec in self.sections:
            for sh in sec.shots:
                for sl in sh.slots:
                    if sl.volume is not None and not 0 <= sl.volume <= 4:
                        problems.append(f"Slot volume must be between 0 and 4 (section '{sec.name}').")
        if self.credits:
            c = self.credits
            if c.placement not in CREDITS_PLACEMENTS:
                problems.append(f"credits.placement must be one of: {', '.join(CREDITS_PLACEMENTS)}.")
            if c.duration < 0:
                problems.append("credits.duration can't be negative (0 = auto).")
            if not 0 <= c.dim <= 1:
                problems.append("credits.dim must be between 0 and 1.")
            if not animatic and credits_background_image(self) and not credits_background_image(self).exists():
                problems.append(f"Credits background image not found: {c.background}")
        if not 0 <= self.clip_sync.max_speed <= 0.5:
            problems.append("clip_sync.max_speed must be between 0 and 0.5.")
        return problems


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

[transitions]
pool = ["fade", "cut", "slideleft"]  # run `ezmvm plugins` to list transitions
mode = "cycle"                       # or "random"
duration = 0.3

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
# See examples/choreography.toml for a full example.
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
# lines = ["Song: Artist - Title", "Footage: Show Name", "Edited by: You"]
# duration = 0.0       # 0 = auto: scroll at a comfortable reading speed
# scroll = true        # false = one static card
# placement = "append" # or "overlap" to roll over the video's last seconds
# dim = 0.6            # overlap: darken the footage behind the text
# background = "black" # appended credits: a color or an image file
"""

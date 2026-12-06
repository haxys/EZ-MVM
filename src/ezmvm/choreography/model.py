"""The choreography model: a project, as the user means it. Every [table] of a project file maps to one
dataclass here, but this module knows nothing about files: reading and writing them is ezmvm.storage's job.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any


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
    # Key beats (seconds from the start of the audio window): times a beat is known to land on. The detected
    # beats are lined up to them, the first is beat 1 of bar 1 (earlier beats are ignored), and each forces a
    # cut. A Lead-in section's end counts as the first. See ezmvm/timeline/key_beats.py.
    key_beats: list[float] = field(default_factory=list)
    # How the beats are laid out: "detected" follows the detector's beats (lined up to the key beats);
    # "steady" spaces them evenly from the key beats at the song's tempo, wherever the detected hits fall.
    # See ezmvm/timeline/beat_grid.py.
    grid: str = "detected"
    bpm: float | None = None   # the song's tempo for a steady grid (tap tempo sets it); None = fitted from the beats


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
    # "beats": every transition lasts its own length in beats (fades 1, centre expand/collapse 2,
    # column cascades 3; docs/user/transitions.md) at the song's tempo where it happens, so it stays in time with the music.
    # "seconds": `duration` / `layout_change_duration` above. Files written before this setting keep seconds.
    unit: str = "beats"
    # Per-transition lengths in beats, overriding the transition's own (e.g. {column_cascade = 4}).
    beat_lengths: dict[str, float] = field(default_factory=dict)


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


ENERGY_LEVELS = ("low", "mid", "high")  # a section's energy, as auto sections measures it
ALIGNMENTS = ("left", "center", "right")  # SlotSpec.align
LEAD_IN = "Lead-in"  # name of the section before the first beat (auto sections makes one for a pickup)

# What Wild Card turns on. Not swing: that is the song's (or section's) feel, not a creative variation.
VARIETY_TOGGLES = ("clips", "transitions", "lengths", "syncopation", "layouts")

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
        starts: list[float] = [0.0, *sorted(cuts)]
        ends: list[float | None] = [*sorted(cuts), None]  # the last part runs to the end of the file
        if len(paths) != len(starts):
            raise ValueError(f"{len(cuts)} cut(s) make {len(starts)} parts, not {len(paths)}")
        out = []
        for k, path in enumerate(paths):
            lo, hi = starts[k], ends[k]

            def inside(t: float, lo: float = lo, hi: float | None = hi) -> bool:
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


INTRO_FADE = 1.0         # seconds a logo opener takes to fade in from black, and again to fade out
INTRO_SCALE = 0.5        # a logo opener's logo fits in this fraction of the frame's width and height
INTRO_BACKGROUND = "black"


@dataclass
class IntroSettings:
    """Something played before the video: a video clip, or a still image (PNG, SVG, ...: a logo opener that
    fades in from black, holds, and fades back to black before the video begins)."""

    path: str
    # Image: how long the whole opener lasts. Clip: only sizes the placeholder when the file is missing (animatics).
    duration: float = 3.0
    # Logo opener only (None = the INTRO_* defaults, so project files only carry what was changed).
    fade: float | None = None        # seconds of fade in, and of fade out
    scale: float | None = None       # the logo fits in this fraction of the frame
    background: str | None = None    # color behind the logo (an FFmpeg color name or #RRGGBB)

    @property
    def fade_seconds(self) -> float:
        """The fade in (and out), never longer than half the opener."""
        fade = INTRO_FADE if self.fade is None else self.fade
        return max(0.0, min(fade, self.duration / 2))

    @property
    def is_image(self) -> bool:
        """True for a logo opener (a still image), False for an intro clip."""
        return Path(self.path).suffix.lower() in IMAGE_SUFFIXES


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
    # Which side of a clip wider than its panel stays in view: "left", "center" or "right". Default: centred;
    # a slot that follows keeps the clip where it was on screen unless this is set (then it re-frames at the cut).
    align: str | None = None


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
    # outer ones, first one side then the other (left, right, left...); "alternate_reverse" starts on the
    # right (right, left, right...). Default transitions: panel_drop.
    pattern: str | None = None
    shots: list[ShotSpec] = field(default_factory=list)  # explicit shots; the rest are generated
    effects: list[EffectSpec] | None = None  # effects for every shot that doesn't set its own
    variety: SectionVariety | None = None    # overrides of the project's [variety] for this section
    # What auto sections found (ezmvm/song/sections.py): sections that sound alike share a letter ("A", "B"...),
    # and each has an energy level, "low", "mid" or "high", relative to the rest of the song.
    group: str | None = None
    energy: str | None = None
    # The section style preset last applied (ezmvm/presets.py), e.g. "Rapid fire". Only a label: the preset's
    # settings were copied into the fields above, where they can be edited like any others.
    preset: str | None = None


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
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".svg", ".svgz")  # PNG, WebP and SVG keep transparency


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

    def has_explicit_footage(self) -> bool:
        return any(sl.clip for sec in self.sections for sh in sec.shots for sl in sh.slots)

    def validate(self, animatic: bool = False) -> list[str]:
        """Return a list of human-readable problems (empty if the project looks renderable).

        Animatics only need the song: missing clips, intro and watermark become placeholders.
        """
        from .rules import problems
        return problems(self, animatic)

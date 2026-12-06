# Project files

A project is a plain [TOML](https://toml.io) file, so the app and the CLI open each other's projects.
`ezmvm init` writes a commented starter, and
[`docs/examples/projects/choreography.toml`](../examples/projects/choreography.toml) shows sections and
shots in use.

- Relative paths are relative to the project file.
- Every table and key is checked when the file is read: a typo is an error, not a silently ignored setting.
- Older files are upgraded as they load (for example `clip_sync.beats_per_bar = N` becomes
  `time_signature = "N/4"`).
- Saving leaves out empty and default settings, so saved files stay short.

Everything below is optional, but a render needs `[audio] path` and at least one clip; an animatic needs only
the song.

## [audio]

| Key | Default | Meaning |
|---|---|---|
| `path` | | The song |
| `start` | 0.0 | Trim: start time in seconds |
| `end` | to the end | Trim: end time in seconds |
| `fade_out` | 2.0 | Seconds the song fades out at the end |
| `duck` | 1.0 | Music level while a slot plays its clip's own sound (0.5 = half; 1.0 = no dip) |

## [output]

| Key | Default | Meaning |
|---|---|---|
| `path` | `output.mp4` | The video to write |
| `width`, `height` | 1920, 1080 | Any resolution, including vertical |
| `fps` | 30 | Frame rate |
| `fit` | `crop` | `crop` to fill the frame, or `pad` to letterbox |
| `crf` | 20 | x264 quality; lower is better |
| `preset` | `medium` | x264 speed/size trade-off |

## [[clips]]

One table per clip, in order.

| Key | Default | Meaning |
|---|---|---|
| `path` | | The clip file |
| `start`, `end` | whole clip | Trim the clip |
| `beats` | `[]` | Marked [visual beats](clips.md#visual-beats), seconds into the file |

## [beats]

| Key | Default | Meaning |
|---|---|---|
| `detector` | `spectral` | Beat detector: `spectral`, `fixed` or `librosa` (`ezmvm plugins` lists them) |
| `every` | 4 | Cut every N beats |
| `offset` | 0 | Skip this many beats before the first cut |
| `min_shot` | 0.75 | Shortest shot, in seconds |
| `time_signature` | `"4/4"` | Beats per bar (`"3/4"`, `"6/8"`...) |
| `subdivision` | 1 | Timeline grid: 1 beats, 2 half beats, 3 thirds, 4 quarter beats |
| `key_beats` | `[]` | Seconds (from the start of the song window) where a beat is known to land. The detected beats up to the next key beat are shifted so one lands on it; the first is beat 1 of bar 1 (earlier beats are ignored); each forces a cut. A `Lead-in` first section's end counts as the first one |
| `grid` | `"detected"` | `"steady"` spaces the beats evenly from the key beats at the song's tempo, wherever the detected hits fall (for a quiet or syncopated beat). Between two key beats a whole number of beats apart, the spacing is fitted to both. `"detected"` follows the detector's beats, lined up to the key beats |
| `bpm` | fitted | The steady grid's tempo. Left out, it is fitted through all the detected beats. A section's own `bpm` still wins inside it |
| `options` | `{}` | Detector options. `fixed` needs `bpm` (and takes `first_beat`); `spectral` takes `bpm_min` (60), `bpm_max` (200), `prior_bpm` (120) and `tightness` (100) |

```toml
[beats]
detector = "fixed"
options = { bpm = 128, first_beat = 0.42 }
```

## [transitions]

| Key | Default | Meaning |
|---|---|---|
| `pool` | `["fade"]` | Transitions to use (see [Transitions](transitions.md)) |
| `mode` | `cycle` | `cycle` through the pool, or `random` |
| `unit` | `beats` | `beats`: each transition lasts its own beats at the song's tempo (see [Transitions](transitions.md#lengths-in-time-with-the-music)); `seconds`: the durations below |
| `beat_lengths` | | Length in beats per transition, e.g. `{ column_cascade = 4 }` |
| `duration` | 0.3 | Seconds (with `unit = "seconds"`) |
| `seed` | | Seed for random picks |
| `layout_change` | automatic | Transitions to use where the layout changes; `[]` uses `pool` there too |
| `layout_change_duration` | 0.6 | Seconds (with `unit = "seconds"`) |

## [sequencer]

| Key | Default | Meaning |
|---|---|---|
| `name` | `sequential` | Clip order when Varied clips is off: `sequential` or `random` |
| `seed` | | The shuffle seed: change it to reshuffle everything auto-fill picks |
| `options` | `{}` | Sequencer options |

## [variety]

See [Auto-fill, variety and patterns](auto-fill.md).

| Key | Default | Meaning |
|---|---|---|
| `clips` | true | Spread shots across source videos |
| `transitions` | false | Random transitions from the pool instead of cycling |
| `lengths` | false | Mix shot lengths inside each phrase |
| `syncopation` | false | Occasional cuts half a beat early; 3+3+2 rhythms |
| `swing` | false | Swung off-beat cuts |
| `swing_amount` | 0.62 | 0.5 straight, 0.67 triplet |
| `layouts` | false | Fill gaps with patterns |
| `patterns` | all | Names of the patterns auto-fill may use |
| `wild` | false | Wild Card: all of the above but swing, whatever they say |

## [[patterns]]

The project's own patterns: `name`, `description`, `weight` (1.0) and `steps`, each step a
`{ layout, bars = 1.0, roles = [...], transition }`. See [Patterns](auto-fill.md#patterns).

## [[sections]]

| Key | Default | Meaning |
|---|---|---|
| `name` | | Shown in the timeline and the animatic |
| `start` | | Seconds from the start of the audio window |
| `end` | next section's start | |
| `bpm` | detected beats | Fixed tempo for this section |
| `first_beat` | | Time of one beat, to phase the `bpm` grid |
| `time_signature` | `[beats]` value | This section's meter |
| `every` | `[beats] every` | Cut every N beats |
| `layout` | `single` | See [Layouts](choreography.md#layouts) |
| `pattern` | | `alternate` or `alternate_reverse`: [side swaps](choreography.md#alternating-side-swaps) |
| `transitions` | `[transitions] pool` | This section's pool |
| `effects` | | Effects for every shot that doesn't set its own; see [Effects](effects.md) |
| `variety` | | Overrides of `[variety]`, e.g. `variety = { lengths = true, patterns = ["Triptych"] }` |
| `color` | automatic | `#RRGGBB` for the timeline and placeholders |
| `group`, `energy` | | Repeat group (`"A"`) and energy (`low`, `mid`, `high`) from [Suggest sections](sections-and-presets.md) |
| `preset` | | The style preset last applied (a label only) |

### [[sections.shots]]

Explicit shots, in order from the section's start; the rest of the section is generated.

| Key | Default | Meaning |
|---|---|---|
| `beats` | the section's `every` | Length in beats; fractions work (1.5, 0.25, 0.3333) |
| `layout` | the section's layout | |
| `slots` | | One table per slot, in the layout's slot order (below) |
| `transition` | automatic | Transition into the next shot |
| `transition_duration` | | Seconds |
| `label` | | |
| `effects` | the section's | `[]` turns them off for this shot |

A slot:

| Key | Meaning |
|---|---|
| `clip`, `start` | A clip and its in-point |
| `label` | Placeholder text (shown in animatics and where there's no clip) |
| `color` | Placeholder color |
| `sync` | `false` keeps the in-point exactly as set (no visual beat sync) |
| `audio`, `volume` | Play the clip's own sound, at this level (1.0 = as recorded) |
| `follow` | Name of a slot in the previous shot whose clip carries on here; see [Continuing a clip](choreography.md#continuing-a-clip-across-a-cut) |
| `align` | `"left"`, `"center"` or `"right"`: which side of a clip wider than its panel stays in view (default centred; a continued clip keeps its place unless set) |

## [clip_sync]

How [visual beats](clips.md#visual-beats) are lined up: `enabled` (true), `max_speed` (0.1), `tolerance`
(0.06 s), `half_beats` (true), `max_shift` (2.0 s).

## [animatic]

| Key | Default | Meaning |
|---|---|---|
| `width`, `height` | 640, 360 | |
| `fps` | 24 | |
| `path` | `<output>_animatic.mp4` | |
| `use_clips` | false | Show real footage where a slot has it |

## [intro], [[overlays]], [credits]

See [Intro, watermark and credits](intro-watermark-credits.md).

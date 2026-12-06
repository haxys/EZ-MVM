# Choreography: sections, shots and layouts

Split the song into **sections** (verse, chorus, drop...), each with its own tempo, cut pacing, layout and
transitions, and place individual **shots** by hand where it matters. Every layout slot holds either a clip
or a labelled color-field **placeholder** ("tiktok A", "wide: city at night"). Whatever you leave open,
[auto-fill](auto-fill.md) generates.

A full worked example lives in [`docs/examples/projects/choreography.toml`](../examples/projects/choreography.toml).

## Sections

```toml
[[sections]]
name = "Chorus"
start = 62.6        # seconds from the start of the audio window
bpm = 128           # optional: a fixed tempo instead of detected beats
every = 2           # cut every 2 beats (default: [beats] every)
layout = "triptych_mirror"
transitions = ["cut", "cut", "wipeleft"]   # this section's pool (default: [transitions] pool)
color = "#d8553b"
effects = [{ type = "pulse", on = "major" }]
```

A section runs to the next section's start (or set `end`). See [Project files](project-file.md#sections)
for every key. Projects without sections work as one section covering the song.

You don't have to mark sections by ear: [Suggest sections](sections-and-presets.md) finds them from the music.

## Shots and slots

Explicit shots come first in a section; the rest of the section is generated from its settings.

```toml
  [[sections.shots]]
  beats = 4                 # fractions too: 1.5, 0.25, 0.3333 (a third)
  layout = "triptych"
  slots = [{ label = "tiktok A" }, { label = "tiktok B" }, { clip = "clips/crowd.mp4", start = 12.5 }]
  transition = "fadewhite"  # into the next shot
```

A slot holds a `clip` (with `start`, its in-point), a `label` for a placeholder, and optionally a `color`.

A clip wider than its panel (a 16:9 clip in a square panel or a triptych column) is centred, with the overflow
cut off on both sides. `align = "left"` lines the clip's left edge up with the panel's left edge, so only its
right side is cut off; `align = "right"` does the opposite. In the app it's the slot's **Align** setting. In a
mirrored panel the copy is mirrored too, so its alignment flips.

```toml
slots = [{ clip = "clips/skate.mp4", align = "right" }, { clip = "clips/crowd.mp4" }, { clip = "clips/drum.mp4", align = "left" }]
```
Editing a generated shot in the Timeline tab **pins** it: it is written out as an explicit shot.

## Layouts

| Layout | Panels | Slots, in order |
|---|---|---|
| `single` | One source fills the frame | `main` |
| `triptych` | Three columns, a different source in each | `left`, `center`, `right` |
| `triptych_mirror` | Centre source, another mirrored on both sides | `center`, `sides` |
| `triptych_repeat` | One source three times, outer ones mirrored | `main` |
| `split` | Two side-by-side halves | `left`, `right` |
| `split_mirror` | One source, right half mirrored | `main` |
| `wide_left` | A widescreen clip centred in the left 2/3, a vertical clip in the right third | `wide`, `narrow` |
| `wide_right` | A vertical clip in the left third, a widescreen clip in the right 2/3 | `narrow`, `wide` |

`slots = [...]` fills them in this order; `follow` names them.

Three columns suit vertical clips: at 1080p each column is 640x1080, close to 9:16; a split half is
960x1080. Empty slots get footage of the matching shape, so the `wide` 2/3 takes widescreen clips and the
`narrow` third vertical ones. A vertical clip in a square or horizontal panel (full frame, the `wide` 2/3) is
invalid: see [Clip shapes](clips.md#clip-shapes-and-caches). Every clip is centred in its panel, so moves between layouts (halves to 2/3,
2/3 to three columns) stay smooth. Later panels in a layout are drawn on top of earlier ones, so a layout
plugin can overlap panels.

## Bars and the beat grid

The beat detector finds beats; the **time signature** (`[beats] time_signature`, default `"4/4"`) says how
many make a bar, so EZ-MVM knows the downbeats. Bars run on through the song: they count from the
first section that starts on a beat (within 50 ms) and holds at least a bar, and a later section boundary
never moves them, even one placed a hair after the beat. A section that changes the time signature starts a
new bar on its first beat (set a one-bar section to `2/4` to absorb an odd bar). A section can set its own (`time_signature = "3/4"` for a waltz bridge). 6/8, 9/8 and
12/8 count dotted-quarter beats, the pulse you'd clap and the one beat trackers usually find: 6/8 is two
beats a bar, each split in three. Downbeats are the tall ticks in the Timeline's beat lane and drive
splitting, major-beat clip sync and the `pulse` / `land` effect options.

The Timeline's **Grid** divides each beat into halves, thirds or quarters (`[beats] subdivision = 2`, 3 or
4). The grid draws faint ticks between beats when zoomed in, adds "Split shot at nearest ¼ beat" to the
right-click menu, sets the step of a shot's length, and snaps dragged section boundaries. Between two beats
the grid is spaced evenly, so it follows a drifting tempo.

## Continuing a clip across a cut

A slot with `follow = "<slot name>"` keeps playing the clip from that slot of the previous shot, from where it
left off and at the same speed (its sound too). In the app it's the slot's **Continues** setting. The previous
shot must have a slot of that name; when an edit in the app changes that (a new layout), the link is dropped.

A continued clip also keeps its place on screen: the new panel is a window onto the same picture, so the
footage doesn't move. Full frame to `wide_left` keeps the clip's left edge on the frame's left edge, and a
triptych column that continues it shows exactly the pixels that were there, so new clips appear to drop in
over it. A layout change into a shot that continues a clip picks `panel_drop` unless you set a transition;
`squeeze_in` / `squeeze_out` and `seam_shift` keep continued clips still too. If the new panel needs picture
the clip didn't have there, it moves as little as it can: it slides until it lines up with the panel's edge,
or scales up if it is too small. This applies with `fit = "crop"` (the default).

Setting `align` on a continued slot re-frames it at the cut instead (left, centre or right of its new panel),
which is a visible jump, so that panel gets the transition rather than carrying on untouched.

```toml
# A full-frame clip, then verticals drop in on the right, the centre and the left, one per beat.
[[sections.shots]]
beats = 1
layout = "single"
slots = [{ clip = "clips/wide.mp4" }]

[[sections.shots]]
beats = 1
layout = "wide_left"
slots = [{ follow = "main" }, { clip = "clips/v1.mp4" }]

[[sections.shots]]
beats = 1
layout = "triptych"
slots = [{ follow = "wide" }, { clip = "clips/v2.mp4" }, { follow = "narrow" }]
transition = "panel_drop"  # same layout: name it (layout changes into a continued clip pick it already)

[[sections.shots]]
beats = 1
layout = "triptych"
slots = [{ clip = "clips/v3.mp4" }, { follow = "center" }, { follow = "right" }]
```

`squeeze_in` looks like one continuous move because the two halves carry on while the third clip pushes in:

```toml
[[sections.shots]]
layout = "split"
slots = [{ clip = "clips/a.mp4" }, { clip = "clips/b.mp4" }]
transition = "squeeze_in"

[[sections.shots]]
layout = "triptych"
slots = [{ follow = "left" }, { clip = "clips/c.mp4" }, { follow = "right" }]
```

## Alternating side swaps

Set a section's `pattern = "alternate"` (the section's **Pattern** setting in the app) and its generated
shots keep the middle slot playing while the outer ones take turns changing: left, then right, then left...
(`pattern = "alternate_reverse"` starts on the right). With `layout = "triptych"` and `every = 1` the centre
third runs one long clip while a side swaps on every beat. The swap uses a `panel_*` transition (default
`panel_drop`); see [Transitions](transitions.md#panel-swaps).

```toml
[[sections]]
name = "Hook"
start = 48.0
every = 1
layout = "triptych"
pattern = "alternate"
transitions = ["panel_drop", "panel_push", "panel_slide"]
```

## One clip, one panel at a time

Auto-fill never shows the same clip in two panels at once: if a picked clip is already on screen in another
panel of the shot (placed there, picked, or carried over), that panel gets another clip, preferably of the
same shape, starting away from the parts of it already shown. Clips you place yourself are left as they are.
Only when there are fewer clips than panels does a clip show twice.

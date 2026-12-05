# EZ Music Video Maker (EZ-MVM)

Turn a song and a folder of clips into a fan music video, with cuts and transitions that land on the beat.
Use the desktop app or the command line; both drive the same engine.

## Install

Nothing needs to be installed first, not even Python.

| Platform | Do this |
|---|---|
| Windows | Double-click `install.cmd` |
| macOS / Linux | Run `./install.sh` in a terminal |

The installer fetches [uv](https://docs.astral.sh/uv/), which downloads a private copy of Python 3.12,
FFmpeg (via `imageio-ffmpeg`) and every library into `.venv/`. Nothing is installed system-wide apart
from uv itself. The first run downloads roughly 300 MB, mostly the Qt GUI toolkit.

> Linux desktops normally have the libraries Qt needs. On a minimal system you may need
> `libegl1 libxkbcommon0 libfontconfig1` from your package manager.

## Use it

**App:** double-click `EZ-MVM.cmd` (Windows) or run `./ezmvm-gui.sh`. Pick a song, add clips, tick the
transitions you like, and press **Render video**.

**Command line** (`ezmvm.cmd` on Windows, `./ezmvm.sh` elsewhere):

```sh
./ezmvm.sh init my_video.toml     # write a commented starter project
./ezmvm.sh render my_video.toml   # render it
./ezmvm.sh animatic my_video.toml # quick low-res preview: color fields instead of footage
./ezmvm.sh timeline my_video.toml # print sections, shots and transitions as a table
./ezmvm.sh export my_video.toml   # save the timeline for Kdenlive (my_video.otio, next to the video)
./ezmvm.sh beats song.mp3         # show the detected tempo
./ezmvm.sh split raw/ clips/      # pre-process: save every scene of every video in raw/ as a clip
./ezmvm.sh clipbeats clips/*.mp4 --project my_video.toml  # suggest each clip's visual beats
./ezmvm.sh plugins                # list transitions, beat detectors, overlays
./ezmvm.sh gui my_video.toml      # open a project in the app
```

Projects are plain TOML files (see `ezmvm init`), so the app and the CLI can open each other's projects.

### Pre-process long videos into scene clips

`ezmvm split INPUT OUTPUT` (or **Split videos into scenes…** on the app's *Music & clips* tab) finds the
cuts already in each video in INPUT and writes every scene as its own clip in OUTPUT, as
`<video>_scene001.mp4` and so on. OUTPUT must be a different folder; `OUTPUT/scenes.csv` records where each
clip came from, and videos that already have clips are skipped, so an interrupted run picks up where it left off.

How cuts are found (the `adaptive` scene detector): each frame is compared with the one before on both a
small HSV copy of the picture and its color histogram, and a cut is called only when that change jumps
well above the frames around it. So pans and shaky footage, where every frame changes, don't split; a
flash that returns to the same picture within ~0.35 s doesn't split; and scenes shorter than 0.6 s merge
into the next. Slow fades and dissolves have no single frame that jumps, so they stay inside one clip.

| Option | Default | Effect |
|---|---|---|
| `--threshold` | 3 | how many times above nearby frames a change must be; lower finds more cuts |
| `--min-length` | 0.6 s | shortest scene; shorter ones merge into the next |
| `--min-score` | 12 | smallest change (0-255) that can count as a cut |
| `--fast` | off | stream copy instead of re-encoding (see below) |
| `-r` | off | include sub-folders, mirrored in OUTPUT |
| `-n` / `--dry-run` | off | only print the cuts found, to tune the options |

By default clips are re-encoded (x264, CRF 17) with a keyframe forced at each cut, so every clip starts on
exactly the right frame. `--fast` copies the streams instead: lossless and many times quicker, but a copy
can only start on a keyframe, so each cut moves to the next keyframe and a clip can start late and carry
the first frames of the next scene. Scene detectors are plugins (`ezmvm.scene_detectors`); `threshold`
is the simple fixed-cutoff version, kept for comparison.

**Missed a cut?** Split a clip by hand: double-click it on the *Music & clips* tab (or in the Timeline's
clip bin), step to the first frame of the new scene with ←/→, and press **✂ Split here** (**C**). The two
parts are saved next to the clip as `<clip>_a.mp4` and `<clip>_b.mp4` (frame-accurate, re-encoded like
above) and take its place in the clip list; the original file is kept, and its marked beats go with the
part they fall in. The dialog moves on to the second part, so you can keep going. From the CLI:
`ezmvm cut CLIP SECONDS... [--project P]`.

### Choreograph first, render later

Split the song into **sections** (verse, chorus, drop...), each with its own tempo, cut pacing, layout and
transitions, and place individual **shots** by hand where it matters. Every layout slot holds either a clip
or a labelled color-field **placeholder** ("tiktok A", "wide: city at night").

`ezmvm animatic` (or **Preview animatic** in the app) renders the whole video in a few seconds at 640x360,
using placeholders for anything without footage. It burns in the section name and BPM, a beat flash, the
name of each transition, and a section strip with a playhead, so you can check the flow against the music
before any footage exists. Missing intro and watermark files become placeholders too.

Layouts: `single`, `triptych` (three different sources), `triptych_mirror` (centre source, mirrored
sides), `triptych_repeat` (one source three times), `split` (two side-by-side halves), `split_mirror`
(one source, right half mirrored), `wide_left` / `wide_right` (a widescreen clip centred in 2/3 of the frame, a
vertical clip in the other third; slots `wide` and `narrow`). Three columns suit vertical clips: at 1080p each
column is 640x1080, close to 9:16; a split half is 960x1080. Empty slots get footage of the matching
shape, so the `wide` 2/3 takes widescreen clips and the `narrow` third vertical ones. Every clip is
centred in its panel, so moves between layouts (halves to 2/3, 2/3 to three columns) stay smooth. Later panels
in a layout are drawn on top of earlier ones, so a layout plugin can overlap panels.

**Suggest sections.** Rather than marking sections by ear, let the app find them: **Suggest sections…** on
the Timeline tab (or `ezmvm sections project.toml`) measures every bar of the song (loudness, brightness, how
busy it is, its timbre and which notes play), marks a boundary where the music stops resembling what came
before, and snaps it to a 4- or 8-bar phrase. Sections that sound alike share a letter and a color (`A1`,
`B1`, `A2`...), and each gets an energy level, low, mid or high, relative to the rest of the song. It doesn't
guess at "verse" or "chorus": repetition and energy can be measured, song-part names can't. Review the list,
tune the phrase length, shortest section, sensitivity and repeat similarity, then **Apply**: the suggestions
replace the sections, keeping their tempo, layout, transitions, effects and variety settings (pinned shots
are dropped; Undo brings everything back). Drag boundaries, rename or delete sections afterwards as usual, and
correct a section's repeat group or energy in its panel. From the CLI, `--apply` writes them into the
project file (`--force` if that drops pinned shots). When the song starts on a pickup, the beats before the
first downbeat get a short `Lead-in` section, so every other section counts its bars from a real "one".

**One clip, one panel at a time.** Auto-fill never shows the same clip in two panels at once: if a picked
clip is already on screen in another panel of the shot (placed there, picked, or carried over), that panel gets
another clip, preferably of the same shape, starting away from the parts of it already shown. Clips you place
yourself are left as they are. Only when there are fewer clips than panels does a clip show twice.

**Section style presets.** Suggest sections can also give each section a ready-made look for its energy
(tick *Style each section with a preset*, on by default; CLI: `ezmvm sections project.toml --apply --presets`).
Low-energy sections get slow cuts and single pictures with soft transitions; mid ones bar-length cuts, wipes
and split screens; high ones fast cuts, triptychs, flashes and beat pulses. Every repeat of a group shares its
preset (the second A looks like the first); auto-fill may reuse the earlier repeats' clips, but shows other
parts of them; groups at the same energy get different presets where possible. Picks follow the
project's seed. A preset just fills in the section's own settings (pace, layout, pattern, transitions, effects,
varied layouts/lengths/syncopation), so you can edit them afterwards; pick another preset for a whole group in
the section's panel (**Style preset**). `ezmvm presets --list` lists them, `ezmvm presets project.toml` shows
the picks (`--apply` to write them, `--seed N` for other picks, `--set "B=Rapid fire"` for one group). The
built-ins live in `ezmvm/data/section_presets.toml`.

**Timeline editor.** The app's **Timeline** tab shows the song's waveform, its sections, the beat grid,
every shot (with a small icon of its layout) and the transitions between them. You can:
- right-click the section lane to add, rename or delete sections (or suggest them from the song), and drag the white handles to move them
  (**S** adds a section at the playhead);
- click a section to set its tempo, time signature, cut pacing, layout, transition pool and color;
- click a shot to change its length in beats (fractions too: 2.5 ends on a half beat), layout, outgoing
  transition, and what goes in each slot
  (a label, or a clip and its in-point). Editing a generated shot **pins** it: it becomes explicit
  and stops following the section's rules. Pinned shots are drawn solid, generated ones dashed;
- right-click a shot to **split** it at the downbeat (first beat of a bar, per the time signature)
  nearest the click, or at the nearest beat when the shot holds no downbeat (a one-bar shot), or at the
  nearest point of the grid (see below). The second
  half carries on the same footage across a plain cut until you give it other clips. The same menu
  **removes** a clip from the slot under the cursor (or from every slot of the shot), so it goes back to
  a placeholder in the animatic and sequencer footage in the render;
- right-click a shot (or select it and press **Delete**) to **remove** it: the previous shot in its
  section grows to cover its time and takes over its outgoing transition (for a section's first shot, the
  next shot starts earlier instead). A section's only shot can't be removed; delete the section instead;
- play the song (**Space**) with a moving playhead, and **tap tempo** (**T**, four or more taps on the
  beat) to set the current section's BPM and phase by ear;
- undo/redo every edit (**Ctrl+Z** / **Ctrl+Y**). **Preview animatic** renders what you see.

**Bars and the beat grid.** The beat detector finds beats; the **time signature** (Beats & transitions tab, or
`[beats] time_signature`, default `"4/4"`) says how many make a bar, so EZ-MVM knows the downbeats. Bars
count from each section's first beat, so start a section on a "one". A section can set its own
(`time_signature = "3/4"` for a waltz bridge). 6/8, 9/8 and 12/8 count dotted-quarter beats, the pulse
you'd clap and the one beat trackers usually find: 6/8 is two beats a bar, each split in three. Downbeats
are the tall ticks in the beat lane and drive splitting, major-beat clip sync and `pulse` / `land` effects.

The toolbar's **Grid** divides each beat into halves, thirds or quarters (`[beats] subdivision = 2`, 3 or
4). The grid draws faint ticks between beats (when zoomed in enough), adds "Split shot at nearest ¼ beat" to
the right-click menu, sets the step of a shot's length, and snaps dragged section boundaries (hold **Alt**
to drag freely). In a project file, any shot length can be a fraction: `beats = 1.5`, `0.25`, or
`0.3333` for a third. Between two beats the grid is spaced evenly, so it follows a drifting tempo.

**Clip bin.** Below the timeline, the bin shows every clip with a thumbnail, its length, orientation
(vertical, horizontal, square; phone rotation metadata is respected) and how often it's used.
- With a shot selected, clips too short to fill it (shot plus outgoing transition, or what a speed ramp
  plays) are dimmed and listed last; click a panel of the shot to check against that slot. The shape
  menu shows only vertical, square (within 5% of 1:1) or horizontal clips.
- Drag a clip from the bin, or files straight from Explorer/Finder, onto a slot of a shot. Dropping
  several clips fills that slot and the ones after it. Dropped files are added to the clip list.
- **Fill empty slots** writes the footage the sequencer would choose into every slot that has no clip
  or color yet, and pins every shot, so you can then swap clips one at a time.
- Footage is matched to slot shape: vertical clips go to tall slots (triptych columns), widescreen clips
  to full-frame shots. If no clip of the right shape exists, any clip is used.
- **Auto-fill variety** (Beats & transitions tab; each section can override it in the timeline panel,
  where a partly-checked box means "same as the project"). Clips you place and shots you pin never change.
  - **Varied clips** (on by default): no two shots in a row from the same source video (scene-split clips
    like `movie_scene004` count as one source), recent sources kept apart, every clip used before one
    repeats. Off: the **Clip order** setting is used instead.
  - **Mix transitions**: random picks from the ticked transitions instead of cycling through them.
  - **Mixed shot lengths**: bars split into shots of different lengths (2+1+1, 4, 2+2...). Bar lines
    still cut, and **Shortest shot** still applies.
  - **Syncopation**: now and then a cut half a beat before the bar line, or a 3+3+2 rhythm across a
    4-beat bar. Every 4th bar line (the phrase) stays on the beat.
  - **Swing**: off-beat cuts land late (**Swing amount**: 0.50 straight, 0.67 triplet).
  - **Varied layouts**: gaps fill with *patterns*, little 1-4 bar edits that change layout and carry
    clips over between shots (a vertical clip holding the centre while new ones drop in at the sides).
    Auto-fill only picks patterns that fit the time left and that your clips can play: each carried-over
    clip must be long enough for its whole run and the right shape for its panel. Picks lean toward your
    footage mix (lots of vertical clips, more triptychs). **Patterns…** (next to the toggles) opens the patterns
    editor: tick the ones this project may use, duplicate a built-in to make your own, edit steps (layout,
    bars, clip roles, transition) with a live preview, and save to your library (all projects) or this
    project only. Each section can narrow the choice in the timeline's section panel. `ezmvm patterns`
    lists them from the command line.
  - **Wild Card** turns all of them on except Swing (that's the song's feel, not a variation), without
    changing their own settings, so turning it off brings back exactly what you had.
  **Patterns** come built in (`src/ezmvm/data/patterns.toml`), from your library (shared by all projects;
  `ezmvm patterns --where` shows the file) and from the project file's own `[[patterns]]`. On a name
  clash the project wins, then the library, then the built-ins. Saving a project in the app copies
  in the library patterns it uses, so later library edits don't change it. A pattern:
  ```toml
  [[patterns]]
  name = "Centre holds, sides alternate"
  weight = 1.5          # how often it's picked
  steps = [             # bars in the section's time signature; roles name a clip per slot
    { layout = "triptych", bars = 1, roles = ["A", "B", "C"], transition = "panel_drop" },
    { layout = "triptych", bars = 1, roles = ["D", "B", "C"] },   # B and C carry over, D is new
  ]
  ```
  Every pick comes from the **Shuffle seed**, per section: same seed, same video; **Reshuffle** rolls a
  new one, and editing one section never changes another.
- **Re-renders reuse unchanged work.** Every rendered shot, joined segment, soundtrack and final picture is
  kept in a render cache, keyed by everything that goes into it (clip files by path, date and size; the
  shot's layout, effects, timing and settings; the FFmpeg build). Rendering again after an edit redoes only
  the shots you changed, the segments around them and the final passes; rendering with no changes just
  re-wraps the file. Segment boundaries follow the content, so inserting a shot doesn't shift every
  segment after it. The cache lives in `<cache folder>/renders`, drops the least recently used pieces past
  10 GB (`EZMVM_RENDER_CACHE_GB`; 0 turns it off), and `ezmvm cache [--clear]` shows or empties it.
- Clip details (length, size, rotation) and thumbnails are cached in your user cache folder
  (`~/Library/Caches/ezmvm`, `%LOCALAPPDATA%\ezmvm`, `~/.cache/ezmvm`; or `$EZMVM_CACHE_DIR`), keyed by
  each file's path, size and modification time, and switching back to an unchanged Timeline reuses it
  as it was. **Re-detect beats** rebuilds everything.
- **Show footage** draws thumbnails in the shots and makes **Preview animatic** use real footage where a
  slot has it (`animatic.use_clips`, or `ezmvm animatic --with-clips`).

**Visual beats.** A clip often has its own rhythm: a foot landing, a punch, a head turn, a door slam.
Mark those moments and EZ-MVM lines them up with the music's beats wherever the clip is used.
- On the *Music & clips* tab, select a clip and press **Mark beats…** (or double-click it, here or in the
  Timeline's clip bin). Play the clip, slowed to ½× or ¼× if you like, and press **B** at each impact.
  Drag markers to move them, **,** / **.** nudge the selected one a frame, **Del** removes it, and
  **PgUp/PgDn** moves to the previous/next clip so you can work through a folder of scenes.
- **Snap taps to motion** (on by default): a tap made while watching lands a little late, so it moves
  back to the strongest moment of impact in the quarter second before it, when there is a clear one.
- **Suggest beats** adds the impacts the `motion` detector finds, as a starting point to review. It
  looks for sudden stops and reversals of movement (and flashes), from a coarse motion field. It does
  well on dance, fight and sports footage and poorly on slow, smooth or shaky handheld shots; that's why
  marking by hand is the main way in. `ezmvm clipbeats CLIP… [--project P]` does the same from the CLI.
- When a slot shows a clip with marked beats, its in-point moves (by up to 2 s, within the clip's trim)
  so the marked beats that are on screen land on a beat of the music. The limit keeps shots cut from one
  long clip from all jumping to its single best moment. Major beats (the first beat of each
  bar, counted from the section's first beat) are preferred, so a clip with a single marked beat lands
  it on a bar start whenever one is on screen; a major beat hidden under the incoming transition
  doesn't count. Only a clip with two or more marked beats can change speed: if that lands one more
  beat, it plays up to 10% faster or slower. A one-beat clip is only ever moved, never retimed. An impact that would land off the
  beat counts against a choice; one landing exactly between two beats counts half. Where nothing fits,
  the in-point stays as it was.
- Per slot, untick **Line up marked beats with the music** in the shot inspector to keep its in-point
  exactly as set. Turn the whole feature off with the checkbox on *Music & clips*, or tune it in the
  project file:

```toml
[[clips]]
path = "clips/fight_scene004.mp4"
beats = [0.733, 1.9, 2.467]   # seconds into the file

[clip_sync]
enabled = true
max_speed = 0.1    # largest speed change, 0.1 = 90%..110%; 0 = never change speed
tolerance = 0.06   # seconds; about two frames at 30 fps
half_beats = true  # an impact halfway between two beats counts half
max_shift = 2.0    # seconds the in-point may move from where the sequencer (or you) put it
```

Major beats (the first beat of each bar) come from the time signature (see "Bars and the beat grid"). Older
project files with `clip_sync.beats_per_bar = N` load as `time_signature = "N/4"`.

`ezmvm timeline P --with-clips` shows the result per slot: `clip.mp4@1.23 ♪2 x1.04` is in-point 1.23 s,
two marked beats on the beat, 104% speed. Visual beat detectors are plugins (`ezmvm.visual_beat_detectors`).

**Clip sound.** By default only the song plays. For a shot where the footage's own sound matters (a
line of dialogue, a crowd roar), tick **Play the clip's own sound with the music** on that slot in the shot
inspector and set its level (100% = as recorded). The sound follows beat sync's speed change with
`atempo`, so it stays in sync and keeps its pitch, and it fades with the transitions into and out of the
shot. Clips without an audio stream are skipped with a warning. **Music under clip sound** on the Output
tab dips the song while clip sound plays (100% = no dip). Timeline playback and the animatic both include it.

```toml
[audio]
duck = 0.5   # music at 50% while a clip's own sound plays (1.0 = off)

[[sections.shots]]
slots = [{ clip = "clips/speech.mp4", start = 3.2, audio = true, volume = 0.8 }]
```

**Shot effects.** Effects are plugins (`ezmvm.effects`), set per section (every shot) or per shot
(overrides the section; `effects = []` turns them off). In the app: the **Effects** box in the section and
shot inspectors. `ezmvm effects` lists every installed effect with its options, defaults and ranges.
Four are built in:

- `speed_ramp`: the clip plays fast (`fast`, default 2x) up to a music beat, then in slow motion (`slow`,
  default 0.4x), with the clip's marked visual beat landing exactly on that beat. `land` picks the beat:
  `middle` (default), `major` (first beat of a bar), `first` or `last`. It uses the clip's marked beats
  (see above) and replaces beat sync for that shot. A slot that continues a ramped slot (`follow`) picks up
  where the ramp ends, still at the slow speed; a ramp never moves a slot that continues the previous shot. Without a marked beat that fits, it lands whatever frame
  falls there. Clip sound, if on, is stretched the same way, so an impact's sound lands on the beat too.
  Slow motion from 24/30 fps footage repeats frames and stutters below about 0.5x: `smooth = "blend"`
  cross-fades frames (cheap, a bit soft); `smooth = "motion"` motion-interpolates them (smoothest, but those
  shots render several times slower; animatics always skip it).
- `pulse`: on each beat a copy of the frame zooms in and fades out over the picture, so the scene "jumps"
  with the music; the picture underneath is untouched. Options: `on` (`beats`, `major` or `half` for
  beats plus off-beats), `zoom` (0.12 = 12% bigger), `opacity` (0.5) and `decay` (0.3 s fade).
- `beat_pop`: on each beat the picture itself pops bigger from the centre, then drops back to full frame
  like something falling under gravity (slow at first, fastest as it lands). Options: `on`, `amount`
  (0.06 = 6% bigger), `fall` (0.25 s back to full frame), `attack` (0 = already full size on the beat's
  frame; raise it for a softer rise) and `bounce` (0 = none; 0.3 adds a small hop when it lands).
- `beat_shake`: each beat jolts the picture with a screen shake that dies down before the next beat, like
  a phone filming from on top of a bass speaker. Options: `on`, `amount` (how far it jumps, 0.015 = 1.5% of
  the frame height), `decay` (0.35 s until it has settled), `speed` (14 shakes a second; lower is a heavy
  wobble, higher a buzz) and `rotate` (0.4 degrees of twist; 0 = slide only). The few pixels it reveals at
  the edges are filled with a mirror of the picture, so there are no black borders.

Effects stack in the order listed, e.g. `[{ type = "beat_pop" }, { type = "beat_shake", on = "major" }]`.

```toml
[[sections]]
name = "Chorus"
start = 62.6
effects = [{ type = "pulse", on = "major", zoom = 0.15 }]

  [[sections.shots]]
  beats = 4
  slots = [{ clip = "clips/kick.mp4" }]
  effects = [{ type = "speed_ramp", fast = 2.5, slow = 0.35, smooth = "blend" }]
```

**Layout transitions.** Where the layout changes, EZ-MVM picks a transition that knows both layouts:
`columns_in` (single to three columns: the columns slide in from the left, right and top),
`center_expand` (three columns to single: the new shot opens in the centre column and widens),
`center_collapse`, `columns_out` and `column_cascade` (left to right; `column_cascade_reverse` runs right to left). Two-up (split) layouts get their own:
`split_close` (single to split: the halves slide in and meet at the seam), `split_open` (split to
single: the halves part and slide off), `split_slide` (split to split: left half pushes up, right half
down; `split_slide_reverse` is its mirror), `squeeze_in` (split to triptych: a third clip opens at the seam and squeezes the halves into an
equal three-way split; from a 2/3 + 1/3 layout the 2/3 panel narrows instead), `squeeze_out` (the
reverse) and `seam_shift` (between two-column layouts with the seam in different places, e.g. halves to
2/3 + 1/3: the seam slides and both panels resize). Set `transitions.layout_change` to a list to
choose them yourself, or to `[]` to use the normal pool. They're built from cheap per-frame filters, so
they cost about the same as a crossfade.

**Alternating side swaps.** Set a section's `pattern = "alternate"` (the **Pattern** setting in the app)
and its generated shots keep the middle slot playing while the outer ones take turns changing: left,
then right, then left... (`pattern = "alternate_reverse"` starts on the right). With `layout = "triptych"` and `every = 1` the centre third runs one long clip
while a side swaps on every beat. The swap uses a `panel_*` transition, which changes only the panels
that get a new clip: `panel_drop` (the default: drops in from the top over the old clip), `panel_push`
(drops in while the old clip drops out the bottom), `panel_slide` / `panel_shove` (in from the nearest
side, over or pushing), `panel_pulse` (the old clip pulses and resolves into the new one), `panel_flash`
and `panel_fade`. List several in the section's `transitions` to cycle them (or set `transitions.mode =
"random"`).

```toml
[[sections]]
name = "Hook"
start = 48.0
every = 1
layout = "triptych"
pattern = "alternate"
transitions = ["panel_drop", "panel_push", "panel_slide"]
```

**Continuing a clip across a cut.** A slot with `follow = "<slot name>"` keeps playing the clip from that
slot of the previous shot, from where it left off and at the same speed (its sound too). That's what
makes `squeeze_in` look like one continuous move: the two halves carry on while the third clip pushes in.
In the app, it's the slot's **Continues** setting.

A continued clip also keeps its place on screen: the new panel is a window onto the same picture, so the
footage doesn't move. Full frame -> `wide_left` keeps the clip's left edge on the frame's left edge, and a
triptych column that continues it shows exactly the pixels that were there, so new clips appear to drop in
over it. A layout change into a shot that continues a clip picks `panel_drop` unless you set a transition;
`squeeze_in`/`squeeze_out` and `seam_shift` keep continued clips still too. If the new panel needs picture
the clip didn't have there (a new 2/3 clip, centred, that continues into `wide_right`, or a 1/3 vertical
going full frame), it moves as little as it can: it slides until it lines up with the panel's edge, or
scales up if it is too small. This applies with `fit = "crop"` (the default).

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

```toml
[[sections.shots]]
layout = "split"
slots = [{ clip = "clips/a.mp4" }, { clip = "clips/b.mp4" }]
transition = "squeeze_in"

[[sections.shots]]
layout = "triptych"
slots = [{ follow = "left" }, { clip = "clips/c.mp4" }, { follow = "right" }]
```

See `examples/choreography.toml`. Projects without sections work as before: one section covering the song.

### Finish the edit in another editor

`ezmvm export my_video.toml` (or **Export to editor…** in the app) writes the resolved timeline as an
[OpenTimelineIO](https://opentimeline.io) file (`.otio`). Open it in **Kdenlive 25.04 or later** with
*File > Import > OpenTimelineIO*; DaVinci Resolve reads it too. `ezmvm export --list` shows the formats
installed (exporters are plugins, so FCPXML or Shotcut's MLT can be added later).

What carries over:

- Every cut, in-point and shot length, on the output's frame grid.
- The song on its own audio track, trimmed to the project's audio window; clips' own sound (where a slot
  plays it) on audio tracks below.
- Fades and dissolves as cross-dissolves (Kdenlive "mixes"), timed as rendered: the new shot fades in from the cut.
- Section starts as timeline guides, named and colored like the sections.
- Placeholder slots as solid color clips with their label (Kdenlive only; other editors show missing media).
- The intro clip or logo image at the start, with everything after it moved along.

What doesn't, because the format (or Kdenlive's importer) has no place for it:

- **Multi-panel layouts.** Each panel is a full-frame clip on its own video track (V1, V2, V3...), and higher
  tracks cover lower ones. The biggest or most central panel goes on the top track, so each shot still shows
  its main picture. A guide at each such shot says which panel is on which track ("triptych: left = a.mp4 on
  V1, ..."), to position and crop them in the editor.
- Other transitions (wipes, slides, layout transitions, panel swaps) become plain cross-dissolves.
- Speed: beat-sync speed changes and speed ramps are written as clip speed (ramps at their average), but
  Kdenlive's importer ignores clip speed, so clips there play at normal speed.
- Shot effects, overlays (the watermark), credits, the logo opener's fades and background, the song's
  fade-out, clip sound levels and ducking.
- The frame size: Kdenlive takes it from the footage, so check *Project > Project Settings*.

The command (and the app) lists what a given project lost after each export.

### Features
- Beat detection with a built-in NumPy tracker (no heavy dependencies), a fixed-BPM grid, or optional librosa.
- Cut every N beats, with a minimum shot length so fast songs don't turn into strobe lights.
- 42 transitions out of the box: hard cut, FFmpeg's `xfade` family, eleven layout-aware column and split-screen transitions, and seven per-panel swaps.
- Clips played in order or sampled at random; trim each clip with `start`/`end`.
- Optional intro before the video: a clip, or a logo opener (a PNG or SVG logo that fades in from black on a
  plain background, holds, and fades back to black; set `[intro] path = "logo.svg"`, or pick an image in the
  GUI's Intro box).
- Watermark image in the corner of your choice (or centred). PNG and SVG logos keep their transparency;
  SVGs are drawn at the size they appear, so they stay sharp.
- Scrolling credits, either after the video
  (over a color or an image) or rolling over its last seconds with the footage darkened behind them.
  With `duration = 0` (Auto) the credits scroll at a comfortable reading speed however many lines there are.
- Crop-to-fill or letterbox framing, any resolution (including vertical), any frame rate.

## How it works

```
song ──> beat detector ──> sections + beat grids ──> shots (explicit or generated)
                                              │      slots: clip, sequencer pick, or placeholder
            each shot composed from its layout's panels (in parallel)
                                              │
     one FFmpeg pass: transitions ─> overlays ─> [intro + main + credits] ─> MP4
```

| Module | Role |
|---|---|
| `ezmvm/choreography/` | The project model (sections, shots, slots, settings) and the rules it must satisfy; no file I/O |
| `ezmvm/storage/` | Project files: TOML to and from the model, upgrading older files |
| `ezmvm/footage/` | What the timeline may know about clip files (`FootageCatalog`), with no FFmpeg |
| `ezmvm/config.py` | Compatibility re-exports of `choreography` and `storage` |
| `ezmvm/plugins/` | Plugin base classes and the registry |
| `ezmvm/builtin/` | Built-in plugins (registered through the same entry points as third-party ones) |
| `ezmvm/timeline/` | The resolved timeline and `build_timeline`, which runs the named resolver stages in `pipeline.py` (sections, plan, patterns, transitions, cast, clip sync, time effects, follows) |
| `ezmvm/autofill/` | Generating what you didn't place: cuts, varied lengths, patterns, transitions, clip casting |
| `ezmvm/effects.py` | Shot effects: resolves them on the timeline, turns time maps into filters |
| `ezmvm/clipsync.py` | Visual beats: lines clips' marked beats up with the music (in-point and speed) |
| `ezmvm/edit.py` | Editing operations on the choreography (sections, pinning, tap tempo, undo), Qt-free |
| `ezmvm/song/` | Song analysis (beats, tempo, loudness envelope) shared by the renderer, CLI and GUI |
| `ezmvm/render/` | Render pipeline: `renderer.py` plans each FFmpeg run as a job, `jobs.py` runs them (work files, render cache); reports progress through one callback |
| `ezmvm/export/` | Timeline export: flattens the timeline into an edit list (tracks of cuts, dissolves, markers) for exporter plugins |
| `ezmvm/app/` | Application layer the front ends share, with no Qt: project document (open, save, unsaved changes), clip-bin imports, UI labels |
| `ezmvm/cli.py`, `ezmvm/gui/` | Thin front ends over the same core (`gui/timeline_editor.py` is the Timeline tab) |

Plugins never call FFmpeg themselves; they return data (beat times, shot lists) or filtergraph snippets.
That keeps them small and lets the core schedule and test them.

## Writing a plugin

Plugin types (in `ezmvm.plugins`): `Transition`, `BeatDetector`, `Sequencer`, `Overlay`, `Layout`,
`SceneDetector`, `VisualBeatDetector`, `Effect` and `Exporter` (writes an `EditList` as another editor's file;
see `ezmvm/builtin/exporters.py`).
A plugin is a class with a `name`; it receives its options from the project file as keyword arguments.
A transition that sets `layout_aware = True` also gets a `ctx` describing the layouts and panel geometry
on both sides of the cut (see `ezmvm/builtin/layout_transitions.py`). To become auto-fill's pick when the
layout changes, a transition overrides `suits(change)` (a `LayoutChange`: panel counts before and after, whether
a two-panel seam stays put, whether a clip continues) and sets `auto_priority` above the built-ins' 10. An `Effect` can retime each clip of a
shot (return a `TimeMap`; the core renders footage and sound from it) and/or filter the composed shot; its
`params` describe its options so the app builds controls for them (see `ezmvm/builtin/effects.py`).
Publish it through an entry point and EZ-MVM, including the app's dropdowns, picks it up automatically:

```toml
[project.entry-points."ezmvm.transitions"]
blinds = "my_package:Blinds"
```

`examples/ezmvm-example-plugin` is a complete, working template with a transition, an overlay and a
shot effect.

### Adding a shot effect

An effect is one class; nothing in the renderer, timeline or GUI changes. The render and the animatic (the app's
**Preview animatic**, with or without footage) run the same per-shot filter, so a new effect works in both.

1. Subclass `ezmvm.plugins.Effect`, give it a `name` (what goes in `type = "..."`) and a `description`
   (the app's tooltip).
2. List its options in `params` as `Param(key, label, default, lo=, hi=, step=, choices=, help=)`. Numbers
   get a number box, `choices` a dropdown, `True`/`False` a checkbox, in the section and shot inspectors and
   in `ezmvm effects`. Read them with `self.option("key")`, which checks the range.
3. Implement `filter(ctx, inp, out)`: return an FFmpeg filtergraph fragment from `[inp]` to `[out]` (the
   whole composed frame, `ctx.width` x `ctx.height` at `ctx.fps`), or `None` to leave the shot alone. Times in
   expressions (`t`, `T`, `it`) run from the shot's first frame. To retime the clips instead, set
   `retimes = True` and implement `retime` (see `speed_ramp`).
4. For beat-driven effects, `ezmvm.plugins` has the building blocks the built-ins use: `on_param()` (the
   shared beats / major / half option), `beat_times(ctx, on)` and `per_beat(times, term)`, which joins one
   expression per beat into one.
5. Register it: a built-in goes in `register()` at the bottom of `ezmvm/builtin/effects.py`; your own
   package declares an entry point instead:

```toml
[project.entry-points."ezmvm.effects"]
vignette_flash = "my_package:VignetteFlash"
```

A complete effect (from the example plugin), darkening the frame's edges on every beat:

```python
from ezmvm.plugins import Effect, Param, beat_times, on_param, per_beat


class VignetteFlash(Effect):
    name = "vignette_flash"
    description = "Darkens the edges of the frame on each beat (example plugin)."
    params = (
        on_param("Flash on", default="major"),
        Param("strength", "Strength", 0.6, lo=0.1, hi=1.0, step=0.05, help="How dark the edges get."),
        Param("decay", "Fade time", 0.25, lo=0.05, hi=1.0, step=0.05, help="Seconds to fade back."),
    )

    def filter(self, ctx, inp, out):
        times = beat_times(ctx, self.option("on"))
        if not times:
            return None
        decay = self.option("decay")
        k = per_beat(times, lambda b, _: f"gte(t,{b})*clip(1-(t-{b})/{decay},0,1)")
        angle = f"PI/5*{self.option('strength')}*({k})"
        return f"[{inp}]vignette=angle='{angle}':eval=frame[{out}]"
```

## Development

```sh
uv sync --extra gui      # includes pytest
uv run pytest
```

Set `EZMVM_FFMPEG` to use a different FFmpeg binary than the bundled one.

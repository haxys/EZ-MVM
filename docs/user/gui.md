# The desktop app

![The Timeline tab](../images/timeline.png)

The window has five tabs and a row of buttons along the bottom:

| Button | What it does |
|---|---|
| **New project** (Ctrl+N; Cmd on a Mac) | Start an empty project with default settings |
| **Open project…** (Ctrl+O), **Save project** (Ctrl+S), **Save as…** (Ctrl+Shift+S) | Project files are plain TOML, so the CLI opens them too. The app asks before Open, New or closing throws away unsaved changes. |
| **Detect beats** | Analyse the song: its tempo (Beats tab) and the Timeline's beats. The Timeline analyses the song by itself when first opened; after that the button reads **Re-detect beats** and rebuilds the analysis (and the clip thumbnails and lengths) |
| **Preview animatic** | Quick low-res render with color fields instead of footage, with beats, sections and transitions marked. Needs only the song. |
| **Export to editor…** | Save the timeline for Kdenlive or Resolve; see [Export to Kdenlive](export.md) |
| **Render video** / **Cancel** | Render the final video |

Below the buttons are a progress bar, a status line and a log.

## Music & clips

- **Song**, with **Start at** / **End at** to trim it (the arrows step a tenth of a second).
- **Video clips**: drop videos or folders onto the list, drag to reorder, **Add clips…** / **Remove**.
- **Mark beats / split…** (or double-click a clip): mark the clip's visual beats, or cut it into parts at
  scene changes the splitter missed (mark cuts with C, then Commit). See [Preparing clips](clips.md).
- **Split videos into scenes…**: pre-process a folder of long videos into one clip per scene.
- **Line up marked beats with the music**: turns visual beat sync on or off for the whole project.

## Timeline

The Timeline tab shows the song's waveform, its sections, the beat grid, every shot (with a small icon of
its layout) and the transitions between them. Generated shots are drawn dashed and pinned (hand-edited)
shots solid; orange ticks are cuts and diamonds are transitions. Ctrl+wheel zooms.

Toolbar: **Play**, **+ Section at playhead**, **Suggest sections…**, **Tap tempo**, **Key beat**, **Steady beats** and
its tempo box, **Zoom + / −**,
**Undo**, **Redo** and **Grid** (beat, ½, ⅓ or ¼). **Re-detect beats** is the button at the bottom of the window.

| Key | Action |
|---|---|
| Space | Play / pause the song with a moving playhead. Play always starts from the play-start marker |
| T | Tap tempo: four or more taps on the beat set the current section's BPM and phase (with **Steady beats** on: the song's tempo). A tapped tempo within 4% of the detected one takes the detected one, which is far more precise |
| Left / Right | Step the playhead (and the play-start marker) to the previous / next beat |
| Shift+Left / Right | Step an eighth of a beat |
| Ctrl+Left / Right | Step a bar, downbeat to downbeat (Cmd on a Mac; the Mac's Ctrl key works too unless macOS uses it to switch Spaces) |
| S | Add a section at the playhead |
| K | Add a key beat at the playhead, or remove the one there |
| [ / ] | Nudge the key beat nearest the playhead 10 ms earlier / later |
| Ctrl+= or + / Ctrl+- or _ | Zoom in / out around the playhead, like a web browser (Cmd on a Mac) |
| Delete | Remove the selected shot |
| Esc | Deselect the shot or section (**Fill empty slots** then fills the whole project) |
| Ctrl+Z / Ctrl+Y | Undo / redo every edit (Cmd on a Mac) |

**Playing a passage again.** Click the ruler or the waveform to move the playhead there; that spot also
gets the green play-start marker (a flag and a dashed line). Pausing leaves the red playhead where it
stopped (so **S** and **T** still work there), but the next **Play** starts again from the marker, so you
can run through one section over and over without moving the playhead back. Click somewhere else to
move the marker. A marker at the very end plays from the top. The arrow keys (click the timeline first so
it has the keyboard) move the playhead and the marker together, from wherever the playhead is, so you can
nudge the start to the exact beat before pressing Space. **Zoom + / −** keep the playhead in the middle of
the view.

**Key beats.** A key beat is a time you know a beat lands on, shown as a purple flag on the ruler with a
line down through the beat lane. The detected beats from it up to the next key beat all move together so
that one lands exactly on it (the detected tempo is kept), so when detection is a little early or late you
fix it with one point. The first key beat (flag **1**) is the song's first beat: beats before it are
ignored, bar 1 starts there, and the first shot runs up to it. Later key beats (flags **K**) re-align the
grid where the song pauses, drops out or shifts. Every key beat forces a cut, and auto-fill counts its
phrases again from there. A section that starts on a key beat also starts a new bar; one inside a section
lines up the beats but leaves the bar count alone.

**The lead-up.** When the first key beat comes well after the song starts, the beats before it are counted
back from it at the tempo of the beats after it. Bars count back too, in that key beat's time signature: in
4/4 the bar ending on bar 1 is bar **0** (the pickup bar, as in sheet music), the one before it bar **-1**,
and so on (a partial bar at the very start gets no number). They are beats like any other: auto-fill cuts
on them, with its phrases counted back from bar 1 so they end on it, and the arrow keys step through them.
A `Lead-in` section is filled with them too.

To set one, put the playhead on the beat (click, or step with the arrow keys while listening) and press
**K** or **Key beat**; right-click the ruler or beat lane to add or remove one there. To fine-tune, drag
its flag (it moves freely, without snapping) or press **[** and **]**. If the song starts with a
`Lead-in` section, the lead-in's end is the first beat: it picks the detected beat the next section starts on
(a boundary dragged a hair after the drop still means the drop), and dragging or nudging the **1** flag moves
the lead-in's end with it, exactly. **Re-detect beats** keeps your key beats and lines the new beats up to
them.

**Missed beats.** Detection can lose a beat where the music goes quiet, which would push every later bar a
beat late. Where the tempo is steady on both sides, a gap that is (nearly) a whole number of beats long gets
its missing beats back, evenly spaced between the beats either side, even across a silent bar or two. Detected
beats are never moved. A gap that isn't a whole number of beats, or where the tempo changes, is left as it is:
put a key beat on the next real beat there.

**Steady beats.** Key beats shift the detected beats but keep their spacing, so where the detector is pulled
around (a heavy syncopated kick drum, with the real beat on a quiet or silent cymbal) the grid still bends
to the drum. Tick **Steady beats** to ignore where the hits fall: the beats are spaced evenly from each key
beat at the song's tempo. Set a key beat on a real beat near the start, and listen. The tempo is fitted
through all the detected beats (it's right whenever the detector found the right tempo, even when it put
the beats in the wrong place), or type one in the tempo box next to it (**auto** = fitted), or tap **T**.
Between two key beats the spacing is fitted so both land on a beat, so a second key beat near the end pins
the tempo exactly; a key beat that isn't a whole number of beats from the one before (the beat shifted)
restarts the grid there instead. A section with its own BPM still uses it. Undo covers both.

**Tap tempo.** Tapping sets the tempo of the section under the playhead and where its beats fall. Twelve
taps are only good to about a BPM, which drifts a beat every minute or two, so a tapped tempo close to the
detected one is swapped for the detected one; tap when the detector got the tempo wrong. A key beat inside
the section re-phases its grid, so taps mostly set the tempo once key beats are in place. With **Steady
beats** on, tapping sets the song's tempo instead (and not the phase: the key beats do that).

**Sections.** Right-click the section lane to add, rename or delete sections, or to suggest them from the
song. Drag the white handles to move a boundary; it lands on the nearest line of the toolbar grid (beat, half
beat...; hold **Alt** to drag freely). Click a
section to edit it in the inspector: name, tempo, time signature, cut pacing, layout, pattern, repeat
group, energy, style preset, transition pool, variety overrides, allowed patterns, effects and color.
In the variety boxes a partly-checked box means "same as the project".

**Shots.** Click a shot to set its length in beats (fractions too: 2.5 ends on a half beat), layout,
outgoing transition and its length, effects, and what goes in each slot: a label, or a clip and its
in-point, whether it continues a clip from the previous shot, how it is aligned in its panel (left, center
or right), whether to line up its marked beats, and whether to play the clip's own sound. Editing a generated shot **pins** it: it becomes explicit and stops
following the section's rules (**Unpin** hands it back). Editing a slot that shows a clip auto-fill picked
(its Clip field says "picked: ...") pins that clip too, so a new in-point, beat sync or sound setting applies
to the clip you see.

If a change leaves a slot continuing a slot the previous shot no longer has (say you changed that shot's
layout), the link is dropped and the status bar says so; the slot gets its own clip. An edit the timeline
can't be built from at all is undone, with the reason in the status bar.

Right-click a shot to:
- **split** it at the nearest downbeat (or the nearest beat when it holds no downbeat, or the nearest grid
  point). The second half carries on the same footage across a plain cut until you give it other clips;
- **remove** a clip from the slot under the cursor, or from every slot of the shot;
- **remove** the shot: the previous shot in its section grows to cover its time and takes over its outgoing
  transition (for a section's first shot, the next shot starts earlier). A section's only shot can't be
  removed; delete the section instead;
- **pin** it, or **unpin** from here.

**Clip bin.** Below the timeline, every clip with a thumbnail, its length, its shape (vertical, horizontal
or square; phone rotation metadata is respected) and how often it's used. Clips are listed alphabetically,
with clips you placed in shots (bold) first.
- Select a shot or a section and the clips it uses jump to the top of the bin, tinted amber.
- Select clips in the bin and every panel on the timeline that shows one is outlined in amber, with an amber
  bar above its shot.
- With a shot selected, clips too short to fill it are dimmed and listed after the ones that fit (except the
  shot's own clips, which stay on top); click a panel of the shot to check against that slot. Vertical clips
  are grayed out the same way when the selected panel is square or horizontal (or, with a whole shot
  selected, when none of its panels is tall). The shape menu shows only vertical, square (within 5% of 1:1)
  or horizontal clips.
- Drag a clip from the bin, or files from Explorer/Finder, onto a slot. Dropping several clips fills that
  slot and the ones after it. Dropped files are added to the clip list. Dragging a vertical clip over a
  square or wide panel highlights it red; dropping it there marks the panel invalid (red hatching and
  **✕ vertical**) and the video won't render until you change the clip or the layout.
- **Fill empty slots** writes the footage auto-fill would choose into every empty slot and pins every shot,
  so you can then swap clips one at a time. With a section selected it fills (and pins) only that section,
  and the button says so (**Fill empty slots in Chorus**); press Esc to deselect and fill the whole project.
- **Show footage** draws thumbnails in the shots and makes **Preview animatic** use real footage where a
  slot has it.

## Beats & transitions

![The Beats & transitions tab](../images/beats-and-transitions.png)

- **Beat sync**: the beat **Detector**, **Cut every** N beats, **Time signature**, **Shortest shot**, and
  the detected **Tempo**.
- **Transitions**: tick the ones to use; **Order** (cycle or random), **Length**, **Clip order** (used when
  Varied clips is off) and **Shuffle seed** with **Reshuffle**.
- **Auto-fill variety**: Varied clips, Mix transitions, Mixed shot lengths, Syncopation, Varied layouts,
  Swing and Swing amount, Wild Card, and **Patterns…** to open the patterns editor.
  See [Auto-fill, variety and patterns](auto-fill.md).

## Intro, watermark, credits

Three boxes, each with a checkbox to turn it on: the **Intro** (a clip or a logo opener), the
**Watermark** and the **Credits**. See [Intro, watermark and credits](intro-watermark-credits.md).

## Output

**Save to**, **Resolution** (1080p, 720p, 4K, vertical 1080x1920, square 1080x1080), **Frame rate**,
**Framing** (crop to fill, or letterbox), **Quality (CRF)**, **Music fade-out** and **Music under clip
sound** (how far the song dips while a clip's own sound plays).

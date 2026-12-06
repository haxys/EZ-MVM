# Preparing clips

## Split long videos into scene clips

`ezmvm split INPUT OUTPUT` (or **Split videos into scenes…** on the app's *Music & clips* tab) finds the cuts
already in each video in INPUT and writes every scene as its own clip in OUTPUT, as `<video>_scene001.mp4`
and so on. OUTPUT must be a different folder; `OUTPUT/scenes.csv` records where each clip came from, and
videos that already have clips are skipped, so an interrupted run picks up where it left off. The app can
also add the new clips to the open project.

How cuts are found (the `adaptive` scene detector): each frame is compared with the one before on both a
small HSV copy of the picture and its color histogram, and a cut is called only when that change jumps well
above the frames around it. So pans and shaky footage, where every frame changes, don't split; a flash that
returns to the same picture within about 0.35 s doesn't split.

Fades and dissolves have no single frame that jumps, so from Sensitivity 2.5 up a second check looks for a
short run of frames that all change a little, and splits it if the run really is a fade: a dissolve splits
where the mix passes half way, a fade through black splits at the black, and a fade out to black splits where
the black begins (a fade in from black stays with its scene). Higher sensitivity accepts longer, subtler
fades (about 1 s at 3, 1.5 s at 5). Below 2.5 fades stay inside one clip, and the edges of a dissolve never
count as hard cuts.

**Sensitivity** (0.5 to 10, default 2) sets how much a frame must stand out to count as a cut. At 0.5 only
cuts where most of the picture changes count, so a cut to a slightly zoomed copy of the same shot can slip by;
from about 1 such subtle cuts count too; from 2.5 quick, bold fades count (see above); around 5 most fades
count and a shaky camera or swift move can start splitting; 10 fires very often.

**Shortest scene** (`--min-length`, 0.6 s) is a hard floor: no clip shorter than it is ever saved, whichever
detector you use. A too-short scene merges into the next one, and a too-short last scene joins the one before
it (judged against where the picture ends, not a soundtrack that runs on past it). In `--fast` mode two cuts
can snap to keyframes close together; any sliver that makes is deleted, the remaining clips are renumbered
without gaps, and the log says how many were "too short to keep".

| Option | Default | Effect |
|---|---|---|
| `-s` / `--sensitivity` | 2 | 0.5 to 10 (the app steps by 0.5); higher finds more cuts, see below |
| `--threshold` | from sensitivity | Advanced: the raw ratio a change must beat nearby frames by; overrides `--sensitivity` |
| `--min-length` | 0.6 s | Shortest scene; no shorter clip is saved (see above) |
| `--min-score` | from sensitivity | Advanced: smallest change (0-255) that can count as a cut; overrides `--sensitivity` |
| `--fast` | off | Stream copy instead of re-encoding (see below) |
| `-r` | off | Include sub-folders, mirrored in OUTPUT |
| `--overwrite` | off | Redo videos that already have clips in OUTPUT |
| `-n` / `--dry-run` | off | Only print the cuts found, to tune the options |
| `-d` / `--detector` | `adaptive` | Scene detector plugin; `threshold` is the simple fixed-cutoff version |

By default clips are re-encoded (x264, CRF 17) with a keyframe forced at each cut, so every clip starts on
exactly the right frame. `--fast` copies the streams instead: lossless and many times quicker, but a copy
can only start on a keyframe, so each cut moves to the next keyframe and a clip can start late and carry the
first frames of the next scene.

### Missed a cut?

Split a clip by hand, into as many parts as you like: double-click it on the *Music & clips* tab (or in
the Timeline's clip bin), step to the first frame of a new scene with ←/→, and press **✂ Cut here** (**C**).
A red dashed line marks the cut; nothing is written yet. Mark every cut you want the same way. To take one
back, press **C** again on its frame or right-click it and choose **Remove cut**; **Cancel cuts** drops them
all. Cuts stay marked on their clip while you move between clips.

When the cuts look right, press **Commit cuts…** and confirm. The parts are saved next to the clip as
`<clip>_a.mp4`, `<clip>_b.mp4`, `<clip>_c.mp4`… (frame-accurate, re-encoded as above) and take its place in
the clip list; the original file is kept, and its marked beats go with the part they fall in. The dialog then
shows the first part (PgDn for the next). Closing the dialog with uncommitted cuts asks before dropping them.

From the CLI: `ezmvm cut CLIP SECONDS... [--project P] [--fast]`.

## Visual beats

A clip often has its own rhythm: a foot landing, a punch, a head turn, a door slam. Mark those moments and
EZ-MVM lines them up with the music's beats wherever the clip is used.

**Marking.** On *Music & clips*, select a clip and press **Mark beats / split…** (or double-click it, here or
in the Timeline's clip bin).

| Key | Action |
|---|---|
| Space | Play / pause (slow it to ½× or ¼× if you like) |
| B | Mark a beat |
| ← / → | Step one frame |
| , / . | Nudge the selected marker a frame |
| Delete / Backspace | Remove the selected marker |
| PgUp / PgDn | Previous / next clip, to work through a folder of scenes |
| C | Mark a cut here (again on the same frame: remove it); **Commit cuts…** writes the parts |

Drag markers to move them. **Snap taps to motion** (on by default) moves a tap, which lands a little late
when made while watching, back to the strongest moment of impact in the quarter second before it, when
there is a clear one.

**Suggest beats** adds the impacts the `motion` detector finds, as a starting point to review. It looks for
sudden stops and reversals of movement (and flashes) from a coarse motion field. It does well on dance,
fight and sports footage and poorly on slow, smooth or shaky handheld shots; that's why marking by hand is
the main way in. From the CLI: `ezmvm clipbeats CLIP... [--project P]`.

**How sync works.** When a slot shows a clip with marked beats, its in-point moves (by up to 2 s, within the
clip's trim) so the marked beats on screen land on beats of the music. The limit keeps shots cut from one
long clip from all jumping to its single best moment. Major beats (the first beat of each bar, on the song's
bar grid) are preferred, so a clip with a single marked beat lands it on a bar start
whenever one is on screen; a major beat hidden under the incoming transition doesn't count. Only a clip
with two or more marked beats can change speed: if that lands one more beat, it plays up to 10% faster or
slower. A one-beat clip is only ever moved, never retimed. An impact that would land off the beat counts
against a choice; one landing exactly between two beats counts half. Where nothing fits, the in-point stays
as it was.

**Half and double time.** Marked beats don't have to pair up 1:1 with the song's beats. A clip whose impacts come twice as fast as the beat (eight steps in a four-beat shot) lands every other impact on a beat, with the ones between on the half beats; a clip at half the tempo lands each impact on every other beat. The speed limit still applies, so this works when the clip is within `max_speed` of exactly double or half the song's tempo. A clip 15% off the beat needs a higher `max_speed` (or beat_warp), not a tempo change.

To land *every* marked beat of a rhythmic clip (dancing, marching...), with the speed varying from beat
to beat, add the [beat_warp](effects.md#beat_warp) shot effect.

Per slot, untick **Line up marked beats with the music** in the shot inspector (`sync = false`) to keep its
in-point exactly as set. Turn the whole feature off on *Music & clips*, or tune it in the project file:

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

`ezmvm timeline P --with-clips` shows the result per slot: `clip.mp4@1.23 ♪2 x1.04` is in-point 1.23 s,
two marked beats on the beat, 104% speed.

## Clip sound

By default only the song plays. For a shot where the footage's own sound matters (a line of dialogue, a
crowd roar), tick **Play the clip's own sound with the music** on that slot in the shot inspector and set
its level (100% = as recorded). The sound follows beat sync's speed change with `atempo`, so it stays in sync
and keeps its pitch, and it fades with the transitions into and out of the shot. Clips without an audio
stream are skipped with a warning. **Music under clip sound** on the Output tab dips the song while clip
sound plays (100% = no dip). Timeline playback and the animatic both include it.

```toml
[audio]
duck = 0.5   # music at 50% while a clip's own sound plays (1.0 = off)

[[sections.shots]]
slots = [{ clip = "clips/speech.mp4", start = 3.2, audio = true, volume = 0.8 }]
```

## Clip shapes and caches

Footage is matched to slot shape: vertical clips go to tall slots (triptych columns), widescreen clips to
full-frame shots. If no clip of the right shape exists, another one that fits is used. Phone rotation
metadata is respected.

**A vertical clip never fills a square or horizontal panel**: it would have to be zoomed in until it looks
grainy. Auto-fill never puts one there (a slot that continues into a wider panel in a later shot gets a clip
that fits both), and patterns that would need it are skipped. A vertical clip you place in such a panel
yourself, or one that continues into it, is marked invalid: red and hatched on the timeline, explained in
the inspector, flagged `✕ INVALID` by `ezmvm timeline`, and the final render won't start until it's fixed
(an animatic still renders, with a warning). Only if a project has nothing but vertical footage for a
wide layout does auto-fill fall back to it, and those slots show as invalid so you can switch the layout.
Wide clips in tall panels are fine: they are cropped, not enlarged.

Clip details (length, size, rotation) and thumbnails are cached in your user cache folder
(`~/Library/Caches/ezmvm`, `%LOCALAPPDATA%\ezmvm`, `~/.cache/ezmvm`; or `$EZMVM_CACHE_DIR`), keyed by each
file's path, size and modification time. **Re-detect beats** (bottom of the window) rebuilds everything.

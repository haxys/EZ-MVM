# Shot effects

Effects are set per section (every shot) or per shot (overrides the section; `effects = []` turns them off).
In the app, use the **Effects** box in the section and shot inspectors. `ezmvm effects` lists every installed
effect with its options, defaults and ranges; `ezmvm effects NAME` shows one.

Effects stack in the order listed:

```toml
[[sections]]
name = "Chorus"
start = 62.6
effects = [{ type = "beat_pop" }, { type = "beat_shake", on = "major" }]

  [[sections.shots]]
  beats = 4
  slots = [{ clip = "clips/kick.mp4" }]
  effects = [{ type = "speed_ramp", fast = 2.5, slow = 0.35, smooth = "blend" }]
```

The beat-driven effects share an `on` option: `beats`, `major` (the first beat of each bar) or `half`
(beats plus off-beats).

## speed_ramp

The clip plays fast (`fast`, default 2x) up to a music beat, then in slow motion (`slow`, default 0.4x), with
the clip's marked [visual beat](clips.md#visual-beats) landing exactly on that beat. `land` picks the beat:
`middle` (default), `major` (first beat of a bar), `first` or `last`. It replaces beat sync for that shot.

A slot that continues a ramped slot (`follow`) picks up where the ramp ends, still at the slow speed; a ramp
never moves a slot that continues the previous shot. Without a marked beat that fits, it lands whatever frame
falls there. Clip sound, if on, is stretched the same way, so an impact's sound lands on the beat too.

Slow motion from 24/30 fps footage repeats frames and stutters below about 0.5x: `smooth = "blend"`
cross-fades frames (cheap, a bit soft); `smooth = "motion"` motion-interpolates them (smoothest, but those
shots render several times slower; animatics always skip it).

## beat_warp

For rhythmic footage, such as dancing: the clip speeds up and slows down a little between its marked
[visual beats](clips.md#visual-beats) so that each one lands on a music beat, not just one or two. Mark the
steps (or claps, hits...) on the clip, then turn on **beat_warp** for the section or shot.

- The shot starts from the marked beat nearest the moment it would have shown on its first beat anyway, and
  lands that one on the first beat the viewer sees (the cut itself, or the first beat after an incoming
  transition). So the shot keeps roughly the part of the clip the sequencer, beat sync or you picked.
- From there each marked beat is paired with a later music beat, in order, at a speed between `1/limit` and
  `limit` (default 1.33: 75% to 133%). A marked beat that would need more than that is skipped (it plays
  through between two beats); a dancer stepping on every other beat lands on every other beat, and one stepping twice per beat lands every other step. It lands as
  many beats as it can, with speeds as close to normal, and as steady from beat to beat, as possible.
- Before the first landed beat and after the last, the clip keeps the nearest speed, slowed if the clip's
  trim runs out of footage. If nothing fits, the shot plays as beat sync left it.
- `ease` (0 to 1, default 0.5) smooths the speed changes: instead of jumping at each beat, the speed glides
  from one stretch's speed to the next around the beat, and the middle of each stretch plays a touch faster
  or slower to make up for it. Every landed beat still hits exactly on its music beat. 0 = the speed jumps
  on each beat; 1 = it is always gliding. Easing never breaks `limit`: a stretch that can't make up the
  difference within it eases less.
- `smooth` works as for `speed_ramp`, for the slower parts.

`ezmvm timeline P --with-clips` shows `warp 4 beats x0.88..x1.25` (slowest and fastest moment); the shot inspector shows how many marked
beats land and the speed range. Clip sound, if on, follows the same speeds (pitch kept). It replaces beat sync
for that shot, and only one retiming effect (this or `speed_ramp`) applies per shot. Exports to video editors
get the shot's average speed.

```toml
effects = [{ type = "beat_warp", limit = 1.25, ease = 0.5 }]
```

## pulse

On each beat a copy of the frame zooms in and fades out over the picture, so the scene "jumps" with the music;
the picture underneath is untouched. Options: `on`, `zoom` (0.12 = 12% bigger), `opacity` (0.5) and `decay`
(0.3 s fade).

## beat_pop

On each beat the picture itself pops bigger from the centre, then drops back to full frame like something
falling under gravity (slow at first, fastest as it lands). Options: `on`, `amount` (0.06 = 6% bigger),
`fall` (0.25 s back to full frame), `attack` (0 = already full size on the beat's frame; raise it for a softer
rise) and `bounce` (0 = none; 0.3 adds a small hop when it lands).

## beat_shake

Each beat jolts the picture with a screen shake that dies down before the next beat, like a phone filming
from on top of a bass speaker. Options: `on`, `amount` (how far it jumps, 0.015 = 1.5% of the frame height),
`decay` (0.35 s until it has settled), `speed` (14 shakes a second; lower is a heavy wobble, higher a buzz)
and `rotate` (0.4 degrees of twist; 0 = slide only). The few pixels it reveals at the edges are filled with
a mirror of the picture, so there are no black borders.

## Your own effects

An effect is one Python class, and the app builds its controls automatically. See
[Writing plugins: shot effects](../developer/plugins.md#shot-effects).

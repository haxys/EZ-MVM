# Auto-fill, variety and patterns

Everything you don't place by hand is generated: where the cuts fall, which layout each shot uses, which
transition joins them and which clip plays in each slot. Clips you place and shots you pin never change.

## Cuts and clip order

- **Cut every** N beats (`[beats] every`, or a section's own `every`) sets the pace.
- **Shortest shot** (`[beats] min_shot`, seconds) keeps fast songs from turning into strobe lights.
- **Clip order** (`[sequencer] name`) is used when Varied clips is off: `sequential` plays through the clips in
  order, `random` picks a random clip and a random moment in it for every shot.
- Trim a clip with `start` / `end` in its `[[clips]]` entry.

## Variety toggles

On the *Beats & transitions* tab (`[variety]` in the project file). Each section can override them in the
Timeline's section panel, where a partly-checked box means "same as the project".

| Toggle | Key | Effect |
|---|---|---|
| **Varied clips** (on by default) | `clips` | No two shots in a row from the same source video (scene-split clips like `movie_scene004` count as one source), recent sources kept apart, every clip used before one repeats |
| **Mix transitions** | `transitions` | Random picks from the ticked transitions instead of cycling through them |
| **Mixed shot lengths** | `lengths` | Bars split into shots of different lengths (2+1+1, 4, 2+2...). Bar lines still cut, and Shortest shot still applies |
| **Syncopation** | `syncopation` | Now and then a cut half a beat before the bar line, or a 3+3+2 rhythm across a 4-beat bar. Every 4th bar line (the phrase) stays on the beat |
| **Swing** | `swing`, `swing_amount` | Off-beat cuts land late (0.50 straight, 0.67 triplet; default 0.62) |
| **Varied layouts** | `layouts` | Gaps fill with *patterns* (below) |
| **Wild Card** | `wild` | Turns on all of the above except Swing (that's the song's feel, not a variation), without changing their own settings, so turning it off brings back exactly what you had |

## Shuffle seed

Every pick comes from the **Shuffle seed** (`[sequencer] seed`), per section: same seed, same video.
**Reshuffle** rolls a new one, and editing one section never changes another.

## Patterns

With **Varied layouts** on, gaps fill with *patterns*: little 1-4 bar edits that change layout and carry
clips over between shots (a vertical clip holding the centre while new ones drop in at the sides). Auto-fill
only picks patterns that fit the time left and that your clips can play: each carried-over clip must be long
enough for its whole run and the right shape for its panel. Picks lean toward your footage mix (lots of
vertical clips, more triptychs).

Patterns come from three places. On a name clash the project wins, then the library, then the built-ins:

1. the project file's own `[[patterns]]`;
2. your **library**, shared by all projects (`ezmvm patterns --where` shows the file; `$EZMVM_PATTERNS`
   overrides it);
3. the built-ins, in `src/ezmvm/data/patterns.toml`.

Saving a project in the app copies in the library patterns it uses, so later library edits don't change it.

**Patterns…** (next to the variety toggles) opens the patterns editor: tick the ones this project may use,
duplicate a built-in to make your own, edit its steps (layout, bars, clip roles, transition) with a live
preview, and save to your library or to this project only. Each section can narrow the choice in the
Timeline's section panel. `ezmvm patterns [project]` lists them.

```toml
[[patterns]]
name = "Centre holds, sides alternate"
description = "The centre plays on while the sides take turns."
weight = 1.5          # how often it's picked, relative to other patterns
steps = [             # bars in the section's time signature; roles name a clip per slot
  { layout = "triptych", bars = 1, roles = ["A", "B", "C"], transition = "panel_drop" },
  { layout = "triptych", bars = 1, roles = ["D", "B", "C"] },   # B and C carry over, D is new
]
```

To limit the patterns a project or section may use, list their names in `[variety] patterns` or a section's
`variety = { patterns = [...] }`.

## Transitions between generated shots

Every cut gets, in order of precedence: the shot's own transition; a layout-aware one where the layout
changes (see [Transitions](transitions.md#layout-transitions)); else one from the section's pool (or the
project's), cycled through or picked at random.

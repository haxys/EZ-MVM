# Transitions

`ezmvm plugins` lists every installed transition with a one-line description, and the *Beats & transitions*
tab lists the same with a checkbox each. Transitions are plugins, so third-party packages can add more; see
[Writing plugins](../developer/plugins.md#transitions).

## Choosing transitions

```toml
[transitions]
pool = ["fade", "cut", "slideleft"]  # the ones to use
mode = "cycle"                       # or "random"
duration = 0.3                       # seconds
layout_change_duration = 0.6
# layout_change = ["center_expand", "columns_in"]   # see below
```

A section can set its own `transitions = [...]` pool, and a shot its own `transition` (into the next shot)
and `transition_duration`. **Mix transitions** in the variety settings picks from the pool at random.

## Continued panels never animate

When a panel carries on the clip from the previous shot (a slot that `follow`s, like the centre of an
[alternating side swap](choreography.md#alternating-side-swaps)), no transition touches it: only the panels
that change animate, and the continued clip keeps playing straight through the cut. This holds for every
transition:

- **Basic transitions** (`fade`, `slideleft`, `circleopen`, ...) run inside each changing panel on its own, so
  in a triptych where the left and right change, each side wipes, slides or fades separately while the
  centre plays on.
- **Layout transitions** (`columns_out`, `center_expand`, ...) run as usual over the rest of the frame, with the
  continued panel held in place on top of them. Moves that fly or slide the whole picture therefore pass
  behind the continued panel; if that looks odd for a cut, a `panel_*` swap usually suits it better.
- `squeeze_in` / `squeeze_out`, `seam_shift` and the `panel_*` swaps already move only the changing parts.

When nothing continues, every transition covers the whole frame as before.

## Basic transitions

`cut` (hard cut on the beat) and FFmpeg's `xfade` family: `fade`, `fadeblack`, `fadewhite`, `dissolve`,
`pixelize`, `distance`, `radial`, `hblur`, `circleopen`, `circleclose`, `zoomin`, `squeezeh`, `squeezev`,
`wipeleft` / `wiperight` / `wipeup` / `wipedown`, `slideleft` / `slideright` / `slideup` / `slidedown` and
`smoothleft` / `smoothright` / `smoothup` / `smoothdown`.

## Layout transitions

Where the layout changes, EZ-MVM picks a transition that knows both layouts:

| Transition | Move |
|---|---|
| `columns_in` | Single to three columns: the columns slide in from the left, right and top |
| `columns_out` | Three columns fly apart (left, right, down) |
| `center_expand` | Three columns to single: the new shot opens in the centre column and widens |
| `center_collapse` | The old shot narrows to the centre column, then closes |
| `column_cascade` / `column_cascade_reverse` | Each column wipes down in turn, left to right / right to left |
| `split_close` | Single to split: the halves slide in and meet at the seam |
| `split_open` | Split to single: the halves part and slide off |
| `split_slide` / `split_slide_reverse` | Split to split: the left half pushes up and the right down (or the reverse) |
| `squeeze_in` | Split to triptych: a third clip opens at the seam and squeezes the halves into an equal three-way split; from a 2/3 + 1/3 layout the 2/3 panel narrows instead |
| `squeeze_out` | The reverse: the centre column squeezes shut |
| `seam_shift` | Between two-column layouts with the seam in different places (halves to 2/3 + 1/3): the seam slides and both panels resize |

Set `transitions.layout_change` to a list to choose them yourself, or to `[]` to use the normal pool. They're
built from cheap per-frame filters, so they cost about the same as a crossfade.

## Panel swaps

The `panel_*` transitions change only the panels that get a new clip, so the others keep playing. They are
what [alternating side swaps](choreography.md#alternating-side-swaps) and many patterns use.

| Transition | Move |
|---|---|
| `panel_drop` | The new clip drops in from the top over the old one (the default for swaps) |
| `panel_push` | Drops in while the old clip drops out the bottom |
| `panel_slide` | Slides in over the old clip from the nearest side |
| `panel_shove` | Slides in from the nearest side, pushing the old clip out |
| `panel_pulse` | The old clip pulses and resolves into the new one |
| `panel_flash` | The changing panels flash white into the new clip |
| `panel_fade` | The changing panels crossfade |

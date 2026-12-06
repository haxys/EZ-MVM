# Writing plugins

Every extension point in EZ-MVM is a plugin: a class with a unique `name` (and a `description`, shown in
`ezmvm plugins` and the app). It is constructed with its options from the project file as keyword arguments
(`self.options`). Plugins never run FFmpeg themselves: they return data (beat times, shot lists, panel
geometry) or FFmpeg filtergraph snippets, and the core schedules, caches and tests them.

The base classes live in `ezmvm.plugins` (`src/ezmvm/plugins/base.py`):

| Base class | Entry point group | Job |
|---|---|---|
| `Transition` | `ezmvm.transitions` | Join two shots in a filtergraph |
| `Effect` | `ezmvm.effects` | Retime a shot's clips and/or filter the composed shot |
| `Exporter` | `ezmvm.exporters` | Write an `EditList` as another editor's project |
| `Overlay` | `ezmvm.overlays` | Draw over the finished video (the watermark) |
| `Layout` | `ezmvm.layouts` | Split the frame into panels |
| `BeatDetector` | `ezmvm.beat_detectors` | `detect(samples, sr)` returns beat times in seconds |
| `Sequencer` | `ezmvm.sequencers` | `plan(clips, lengths, rng)` returns one `Shot` (clip, start, length) per length |
| `SceneDetector` | `ezmvm.scene_detectors` | `detect(frames)` returns where new scenes start |
| `VisualBeatDetector` | `ezmvm.visual_beat_detectors` | `analyse(frames)` returns a per-frame impact strength; `pick` turns it into beats |

## Registering

Publish a plugin through an entry point in your package's `pyproject.toml`. EZ-MVM, including the app's
dropdowns, lists, and effect controls, picks it up automatically:

```toml
[project.entry-points."ezmvm.transitions"]
blinds = "my_package:Blinds"          # a plugin class
my_pack = "my_package:register"       # or a function(registry) that registers several
```

Install the package into EZ-MVM's environment (`uv pip install -e path/to/package` from the EZ-MVM folder)
and check with `ezmvm plugins`. A plugin that fails to load is reported and skipped; it never takes the app
down. Built-ins register the same way: see the `register()` function at the bottom of each module in
`src/ezmvm/builtin/` and the entry points in EZ-MVM's own `pyproject.toml`.

[`docs/examples/plugins/ezmvm-example-plugin`](../examples/plugins/ezmvm-example-plugin) is a complete,
working template with a transition, an overlay and a shot effect.

## Transitions

```python
from ezmvm.plugins import Transition


class Blinds(Transition):
    name = "blinds"
    description = "Venetian blinds (example plugin)."

    def filter(self, left, right, out, offset, duration, **kw):
        size = int(self.options.get("size", 40))
        # xfade's custom mode: P runs from 1 to 0 over the transition; A is the old shot, B the new.
        expr = f"if(gt(mod(Y\\,{size})/{size}\\,P)\\,B\\,A)"
        return (f"[{left}][{right}]xfade=transition=custom:expr='{expr}':"
                f"duration={duration:.3f}:offset={offset:.3f}[{out}]")
```

`filter` returns a filtergraph fragment reading `[left]` (everything so far) and `[right]` (the next shot)
and writing `[out]`. The transition starts `offset` seconds into `left` (always on a beat) and lasts
`duration` seconds.

- `uses_duration = False` marks a hard cut: the planner gives it zero duration.
- `beats` (default 1) is how long it lasts when lengths follow the tempo: about 1 for an all-at-once move, one
  beat per step for one that runs in steps.
- `layout_aware = True` makes the core pass `ctx`, a `TransitionContext` describing the layouts and panel
  geometry on both sides of the cut (`from_panels`, `to_panels`, which parts `changed` and which are `kept`,
  seams and column spans). See `src/ezmvm/builtin/layout_transitions.py`.
- Continued panels: where a slot `follow`s a clip that stays put on screen, that part of the frame
  (`ctx.kept`) must not animate. By default the renderer lays the new shot's kept panels back over your
  transition while it runs (`render.filters.pin_kept`), so any transition is continuity-safe without extra
  work. Set `keeps_continuity = True` if your transition handles `ctx.kept` itself (the `panel_*` swaps, the
  xfade family, `squeeze_*`, `seam_shift`), which skips that overlay.
- To become auto-fill's pick when the layout changes, override the class method `suits(change)` (a
  `LayoutChange`: panel counts before and after, whether a two-panel seam stays put, whether a clip
  continues) and set `auto_priority` above the built-ins' 10 (they use 1 for fallbacks, 10 for a specific
  change and 100 for continued clips; ties go by name).

## Shot effects

An effect is one class; nothing in the renderer, timeline or GUI changes. The render and the animatic (with or
without footage) run the same per-shot filter, so a new effect works in both.

1. Subclass `ezmvm.plugins.Effect` and give it a `name` (what goes in `type = "..."`) and a `description`
   (the app's tooltip).
2. List its options in `params` as `Param(key, label, default, lo=, hi=, step=, choices=, help=)`. Numbers
   get a number box, `choices` a dropdown and `True`/`False` a checkbox, in the section and shot inspectors
   and in `ezmvm effects`. Read them with `self.option("key")`, which checks the range.
3. Implement `filter(ctx, inp, out)`: return an FFmpeg filtergraph fragment from `[inp]` to `[out]` (the whole
   composed frame, `ctx.width` x `ctx.height` at `ctx.fps`), or `None` to leave the shot alone. Times in
   expressions (`t`, `T`, `it`) run from the shot's first frame. `ctx` (an `EffectContext`) also carries the
   shot's music `beats`, its `strong` (major) beats, the incoming transition's length and whether this is an
   animatic.
4. To retime the clips instead, set `retimes = True` and implement `retime(ctx, visual, lo, hi, hint)`,
   returning a `TimeMap` (see `speed_ramp` and `beat_warp` in `src/ezmvm/builtin/effects.py`). Only one
   retiming effect applies per shot; the core renders footage and sound from the map. Set the map's `anchors`
   to the output times where marked beats land, and the app reports them as beat hits.
5. For beat-driven effects, `ezmvm.plugins` has the building blocks the built-ins use: `on_param()` (the
   shared beats / major / half option), `beat_times(ctx, on)` and `per_beat(times, term)`, which joins one
   expression per beat into one.
6. Register it: a built-in goes in `register()` at the bottom of `src/ezmvm/builtin/effects.py`; your own
   package declares an entry point:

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

## Exporters

The core flattens the resolved timeline into an `EditList` (`ezmvm.export`: tracks of cuts, dissolves and
markers, on the output's frame grid); an exporter only translates it.

```python
from pathlib import Path

from ezmvm.export import EditList
from ezmvm.plugins import Exporter


class MyFormat(Exporter):
    name = "myformat"
    description = "My editor's project file."
    suffix = ".myf"                  # file extension, with the dot
    label = "My Format (My Editor)"  # shown in file dialogs

    def unavailable(self):
        return None                  # or why it can't run here, e.g. a missing library

    def write(self, edit: EditList, path: Path) -> list[str]:
        ...                          # write the file
        return []                    # what this format can't carry, in plain words (on top of edit.dropped)
```

Register it under `ezmvm.exporters`. `ezmvm export --list` and the app's **Export to editor…** dialog then
offer it, and `ezmvm export -f myformat` (or an output path ending in `.myf`) uses it. The OpenTimelineIO
exporter in `src/ezmvm/builtin/exporters.py` is the reference.

## Overlays

```python
from ezmvm.plugins import Overlay


class CinemaBars(Overlay):
    name = "cinema_bars"
    description = "Letterbox bars for a 2.39:1 look (example plugin)."

    def filter(self, ctx, inp, out):
        bar = max(0, int((ctx.height - ctx.width / float(self.options.get("ratio", 2.39))) / 2))
        return (f"[{inp}]drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,"
                f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill[{out}]")
```

`ctx` is an `OverlayContext`: frame size, fps, duration, `resolve(path)` for project-relative files and
`add_input("-i", "logo.png")`, which adds an FFmpeg input and returns its stream index. When `ctx.animatic` is
true, missing files should become placeholders. Projects use it as `[[overlays]] type = "cinema_bars"`.

## Layouts

A `Layout` names its `slots` (in order) and returns `panels(width, height)`: `Panel(x, y, w, h, slot,
hflip=False)`. Several panels may show the same slot (mirrored sides). Panels drawn later are on top. See
`src/ezmvm/builtin/layouts.py`.

## Detectors and sequencers

`BeatDetector`, `SceneDetector` and `VisualBeatDetector` receive decoded data (mono float samples, or small
RGB frames at `analysis_size`) and return times; the core does the decoding. `Sequencer.plan` gets the clips,
the shot lengths and a seeded `random.Random`; set `per_section = True` to be called once per section so
edits in one section never re-roll another. The built-ins in `src/ezmvm/builtin/` are short and documented.

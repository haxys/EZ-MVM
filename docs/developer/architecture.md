# Architecture

EZ-MVM is a Python package (`src/ezmvm`) with two thin front ends, the CLI and a PySide6 app, over one
core. FFmpeg (bundled through `imageio-ffmpeg`) does all the video work; plugins describe what to do and
the core runs FFmpeg.

## Data flow

```
song ──> beat detector ──> sections + beat grids ──> shots (explicit or generated)
                                              │      slots: clip, sequencer pick, or placeholder
            each shot composed from its layout's panels (in parallel)
                                              │
     one FFmpeg pass: transitions ─> overlays ─> [intro + main + credits] ─> MP4
```

1. **Song analysis** (`ezmvm/song/`) decodes the audio window and finds beats and loudness. The renderer,
   CLI and GUI all ask this module, so they agree on where the beats are.
2. **Timeline resolution** (`ezmvm/timeline/`) turns the project (what the user means) into a concrete
   `Timeline` (what plays when, slot by slot). It is the single source of truth for the render, the
   animatic, the Timeline tab and export.
3. **Rendering** (`ezmvm/render/`) plans each FFmpeg run as a job, then runs them.

## Layers

| Layer | Packages | May depend on |
|---|---|---|
| Front ends | `ezmvm.cli`, `ezmvm.gui` | everything below |
| Application | `ezmvm.app`: project document (open, save, unsaved changes), clip-bin imports, UI labels, export use case | the domain and infrastructure |
| Domain | `choreography`, `footage`, `timeline`, `autofill`, `song`, `storage`, `edit`, `clipsync`, `effects`, `grid`, `framing`, `patterns`, `presets`, `export` | plugins, each other (within the rules) |
| Infrastructure | `render`, `render_cache`, `media` (FFmpeg wrappers), `scenes`, `clip_analysis` | the domain |
| Extension points | `plugins` (base classes, registry), `builtin` (built-in plugins) | |

The core never imports Qt, the GUI or the CLI, and the domain never imports the application layer. These
rules are enforced in CI; see [Architecture rules](import-rules.md).

## Modules

| Module | Role |
|---|---|
| `choreography/` | The project model (sections, shots, slots, settings) and the rules it must satisfy (`rules.py`); no file I/O |
| `storage/` | Project files: TOML to and from the model, upgrading older files (`migrate`), the `init` template |
| `footage/` | `FootageCatalog`, the port through which the timeline learns about clip files, with no FFmpeg |
| `config.py` | Compatibility re-exports of `choreography` and `storage` for plugins and scripts |
| `plugins/` | Plugin base classes (`base.py`), the registry, beat-effect helpers (`beat_fx.py`) |
| `builtin/` | Built-in plugins, registered through the same entry points as third-party ones |
| `timeline/` | The resolved `Timeline` (`model.py`) and `build_timeline`, which runs the resolver stages in `pipeline.py` |
| `autofill/` | Generating what the user didn't place: cuts, varied lengths, patterns, transitions, clip casting, seeding |
| `effects.py` | Shot effects in the core: resolving them on the timeline, turning time maps into filters |
| `clipsync.py` | Visual beats: lining clips' marked beats up with the music (in-point and speed) |
| `edit.py` | Editing operations on the choreography (sections, pinning, splitting, tap tempo), Qt-free |
| `grid.py` | Time signatures, bars, subdivisions |
| `framing.py` | Where each clip sits on screen, so continued clips keep their framing |
| `patterns.py`, `presets.py` | Pattern library (built-in, user, project) and section style presets; data in `data/` |
| `credits.py` | Credits layout (size, length, speed), Qt- and FFmpeg-free |
| `song/` | Beats, tempo, loudness (`analysis.py`) and suggested sections (`sections.py`), pure NumPy |
| `render/` | `renderer.py` plans FFmpeg runs as jobs, `jobs.py` runs them (work files, render cache), `audio.py` the soundtrack, `filters.py` shared snippets |
| `render_cache.py` | Reuses rendered shots, segments and final passes across renders |
| `export/` | Flattens the timeline into an `EditList` (tracks of cuts, dissolves, markers) for exporter plugins |
| `media.py`, `scenes.py`, `clip_analysis.py` | FFmpeg wrappers, scene splitting, visual beat suggestion |
| `app/` | Application layer the front ends share, with no Qt |
| `cli.py`, `gui/` | Front ends (`gui/timeline_editor.py` is the Timeline tab) |

## Timeline resolution

`build_timeline` runs named stages in order on one `Resolution`. The order is part of the contract:

| Stage | Job |
|---|---|
| `sections` | Sections of the song and their beat grids (`beat_grid.py`: detected or steady), lined up to the key beats (`key_beats.py`: the first is bar 1, each forces a cut), with missed beats in a steady tempo filled in (`missed_beats.py`) |
| `plan` | Explicit shots, then a gap filler for the rest (`GridFill`, `VariedFill`, `PatternFill`) |
| `section patterns` | Section-level rules such as `pattern = "alternate"` |
| `transitions` | Every cut's transition: the shot's own, a layout-aware pick, or the pool |
| `cast` | Who plays in each slot: explicit clips and placeholders, then sequencer picks matched to slot shape |
| `clip sync` | Moving in-points (and speed) so marked visual beats land on music beats |
| `time effects` | Retiming effects such as `speed_ramp` and `beat_warp` |
| `follows` | Continued clips pick up where the previous slot stopped |

A test (or a tool) can stop after any stage (`run(..., until="cast")`) and inspect what it produced.
Every random pick is seeded per section and per purpose (`autofill/seeding.py`), so the same seed gives the
same video and editing one section never re-rolls another.

## Rendering

The renderer runs analyse → timeline → compose each shot (in parallel) → join shots in segments → final
passes (sound, picture, mux). Each stage plans `FFmpegJob`s; the `Executor` alone writes work files, consults
the render cache and starts FFmpeg. The same pipeline renders the animatic.

Every job's output is keyed by everything that goes into it (the command line, its filter script, the files
it names by path, date and size, and the FFmpeg build), so a re-render after an edit redoes only the changed
shots, the segments around them and the final passes. Segment boundaries follow the content, so inserting a
shot doesn't shift every segment after it.

## Plugins

Plugins never call FFmpeg themselves; they return data (beat times, shot lists, panel geometry) or
filtergraph snippets. That keeps them small and lets the core schedule, cache and test them. See
[Writing plugins](plugins.md).

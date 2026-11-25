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
./ezmvm.sh beats song.mp3         # show the detected tempo
./ezmvm.sh plugins                # list transitions, beat detectors, overlays
./ezmvm.sh gui my_video.toml      # open a project in the app
```

Projects are plain TOML files (see `ezmvm init`), so the app and the CLI can open each other's projects.

### Features
- Beat detection with a built-in NumPy tracker (no heavy dependencies), a fixed-BPM grid, or optional librosa.
- Cut every N beats, with a minimum shot length so fast songs don't turn into strobe lights.
- 24 transitions out of the box (hard cut plus FFmpeg's `xfade` family), cycled or picked at random.
- Clips played in order or sampled at random; trim each clip with `start`/`end`.
- Optional intro clip prepended to every video, image watermark, and a credits end card.
- Crop-to-fill or letterbox framing, any resolution (including vertical), any frame rate.

## How it works

```
song ──> beat detector ──> cut points ──> sequencer picks footage per shot
                                              │
             shots normalised to size/fps (in parallel)
                                              │
     one FFmpeg pass: transitions ─> overlays ─> [intro + main + credits] ─> MP4
```

| Module | Role |
|---|---|
| `ezmvm/config.py` | Project model, loaded from and saved to TOML |
| `ezmvm/plugins/` | Plugin base classes and the registry |
| `ezmvm/builtin/` | Built-in plugins (registered through the same entry points as third-party ones) |
| `ezmvm/timeline.py` | Beats to cut points, transition choice, shot lengths |
| `ezmvm/render.py` | Render pipeline; reports progress through one callback |
| `ezmvm/cli.py`, `ezmvm/gui/` | Thin front ends over the same core |

Plugins never call FFmpeg themselves; they return data (beat times, shot lists) or filtergraph snippets.
That keeps them small and lets the core schedule and test them.

## Writing a plugin

There are four plugin types: `Transition`, `BeatDetector`, `Sequencer` and `Overlay` (in `ezmvm.plugins`).
A plugin is a class with a `name`; it receives its options from the project file as keyword arguments.
Publish it through an entry point and EZ-MVM, including the app's dropdowns, picks it up automatically:

```toml
[project.entry-points."ezmvm.transitions"]
blinds = "my_package:Blinds"
```

`examples/ezmvm-example-plugin` is a complete, working template with a transition and an overlay.

## Development

```sh
uv sync --extra gui      # includes pytest
uv run pytest
```

Set `EZMVM_FFMPEG` to use a different FFmpeg binary than the bundled one.

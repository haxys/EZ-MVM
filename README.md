# EZ Music Video Maker (EZ-MVM)

Turn a song and a folder of clips into a fan music video, with cuts and transitions that land on the beat.
Use the desktop app or the command line; both drive the same engine and open the same project files.

![The Timeline tab: sections, beat grid, shots and transitions over the song, with the clip bin below](docs/images/timeline.png)

- **Beat-synced editing.** A built-in beat tracker, per-section tempo and time signatures, cuts every N
  beats or in varied rhythms.
- **Choreograph first, render later.** Sections, hand-placed shots, split-screen and triptych layouts, and a
  seconds-long animatic that works before you have any footage.
- **Auto-fill.** Whatever you don't place is generated: varied clips, layouts, patterns and transitions,
  repeatable from a seed. Sections can be suggested from the song and styled by energy.
- **46 transitions** including layout-aware moves and per-panel swaps, plus beat-driven shot effects.
- **Visual beats.** Mark (or detect) impacts in a clip and they land on the music's beats.
- **Finishing touches.** Logo opener, watermark, scrolling credits, and export to Kdenlive.
- **Plugins** for transitions, effects, layouts, detectors, overlays and exporters.

## Install

Nothing needs to be installed first, not even Python.

| Platform | Do this |
|---|---|
| Windows | Double-click `install.cmd` |
| macOS / Linux | Run `./install.sh` in a terminal |

The installer fetches [uv](https://docs.astral.sh/uv/), which downloads a private copy of Python, FFmpeg and
every library into `.venv/` (about 300 MB on first run). See [Getting started](docs/user/getting-started.md)
for details.

## Quick start

**App:** double-click `EZ-MVM.cmd` (Windows) or run `./ezmvm-gui.sh`. Pick a song, add clips, tick the
transitions you like, and press **Render video**.

**Command line** (`ezmvm.cmd` on Windows, `./ezmvm.sh` elsewhere):

```sh
./ezmvm.sh init my_video.toml      # write a commented starter project
./ezmvm.sh animatic my_video.toml  # quick low-res preview with color fields
./ezmvm.sh render my_video.toml    # render the video
```

## Documentation

- **Users:** [Getting started](docs/user/getting-started.md) · [The desktop app](docs/user/gui.md) ·
  [Project files](docs/user/project-file.md) · [Command line](docs/user/cli.md) ·
  [Troubleshooting](docs/user/troubleshooting.md)
- **Developers:** [Architecture](docs/developer/architecture.md) ·
  [Writing plugins](docs/developer/plugins.md) · [Testing](docs/developer/testing.md) ·
  [Git workflow](docs/developer/git-workflow.md)

Everything else is in the [documentation index](docs/README.md), with
[examples](docs/examples/README.md) of a choreographed project and a plugin package.

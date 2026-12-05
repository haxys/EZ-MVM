# EZ-MVM documentation

## For users

| Page | What's in it |
|---|---|
| [Getting started](user/getting-started.md) | Install, first video in the app or from the command line, core ideas |
| [The desktop app](user/gui.md) | Every tab: Music & clips, Timeline, Beats & transitions, Intro/watermark/credits, Output |
| [Choreography](user/choreography.md) | Sections, shots, slots, layouts, bars and the beat grid, continued clips, side swaps |
| [Preparing clips](user/clips.md) | Splitting videos into scenes, visual beats, clip sound |
| [Auto-fill, variety and patterns](user/auto-fill.md) | How unplaced shots are generated, variety toggles, the shuffle seed, patterns |
| [Suggested sections and presets](user/sections-and-presets.md) | Finding sections from the song, style presets by energy |
| [Transitions](user/transitions.md) | Basic, layout-aware and per-panel transitions |
| [Shot effects](user/effects.md) | speed_ramp, beat_warp, pulse, beat_pop, beat_shake |
| [Intro, watermark and credits](user/intro-watermark-credits.md) | Intro clip or logo opener, watermark, credits |
| [Export to Kdenlive](user/export.md) | OpenTimelineIO export: what carries over and what doesn't |
| [Project files](user/project-file.md) | Every table and key of the TOML project format |
| [Command line](user/cli.md) | Every `ezmvm` command and environment variable |
| [Troubleshooting](user/troubleshooting.md) | Common problems and fixes |

## For developers

| Page | What's in it |
|---|---|
| [Development setup](developer/setup.md) | Environment, dependencies, system libraries |
| [Architecture](developer/architecture.md) | Layers, modules, timeline resolution stages, the render pipeline |
| [Architecture rules](developer/import-rules.md) | The import-linter contracts and why they exist |
| [Writing plugins](developer/plugins.md) | Plugin types, entry points, transitions, effects, exporters, overlays |
| [Testing](developer/testing.md) | CI checks, fixtures, goldens |
| [Git workflow](developer/git-workflow.md) | `dev` branch, one pull request to `main` per milestone |

## Examples

[`examples/`](examples/README.md): a choreographed example project and a template plugin package.

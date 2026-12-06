# Command line

On Windows run `ezmvm.cmd`, elsewhere `./ezmvm.sh`; both run the `ezmvm` command installed in `.venv/`.
Every command is a thin wrapper over the same engine the app uses, and `ezmvm COMMAND --help` describes its
options. `-v` / `--verbose` (before the command) prints more detail; `--version` prints the version.

| Command | What it does |
|---|---|
| `init [PROJECT]` | Write a commented starter project (default `project.toml`; `--force` overwrites) |
| `render PROJECT` | Render the video (`-o` other output path, `--keep-temp` keep intermediate files) |
| `animatic PROJECT` | Quick low-res preview with color fields (`--with-clips` shows real footage where it exists) |
| `timeline PROJECT` | Print the resolved sections, shots and transitions as a table (`--with-clips` resolves footage as the render would) |
| `export [PROJECT]` | Write the timeline for another editor; see [Export](export.md) (`-o`, `-f FORMAT`, `--list`) |
| `beats AUDIO` | Detect the beats in an audio file and show the tempo (`-d DETECTOR`, `--list` prints every beat, `-k SECONDS` lines them up to a key beat, repeatable; `--project P` uses the project's song, lead-in and key beats instead; `--steady` spaces them evenly from the key beats, `--bpm N` sets its tempo) |
| `keybeats PROJECT` | List a project's key beats and beat grid (`--add SECONDS`, `--remove SECONDS`, `--move FROM TO` to nudge one, `--clear`; `--steady` / `--detected` picks the grid, `--bpm N` its tempo, `--bpm 0` fits it) |
| `sections PROJECT` | Suggest the song's sections; see [Suggested sections](sections-and-presets.md) |
| `presets [PROJECT]` | Style sections with presets by energy and repeat group (`--list`, `--apply`, `--seed`, `--set GROUP=PRESET`) |
| `split INPUT OUTPUT` | Split every video in a folder into one clip per scene; see [Preparing clips](clips.md) |
| `cut CLIP AT...` | Cut one clip into parts at the given seconds (`--project P` swaps them into a project, `--fast`) |
| `clipbeats CLIP...` | Suggest each clip's visual beats (`--project P` adds them, `--replace`, `-d`, `--sensitivity`, `--min-gap`) |
| `plugins` | List installed transitions, beat detectors, sequencers, overlays, layouts, scene and visual beat detectors, effects and exporters |
| `effects [NAME]` | List the shot effects with their options, defaults and ranges |
| `patterns [PROJECT]` | List the patterns auto-fill can use (`--where` prints your library file) |
| `cache` | Show the render cache's size and limit (`--clear` empties it) |
| `doctor` | Check the installation: Python, FFmpeg, the GUI toolkit and every plugin |
| `gui [PROJECT]` | Open the app |

## Examples

```sh
./ezmvm.sh init my_video.toml
./ezmvm.sh animatic my_video.toml
./ezmvm.sh timeline my_video.toml
./ezmvm.sh render my_video.toml
./ezmvm.sh export my_video.toml                       # my_video.otio, next to the video
./ezmvm.sh beats song.mp3
./ezmvm.sh keybeats my_video.toml --add 1.32 --move 64.10 64.13   # first beat, then nudge a later one
./ezmvm.sh split raw/ clips/ -r                       # every scene of every video under raw/
./ezmvm.sh clipbeats clips/*.mp4 --project my_video.toml
./ezmvm.sh sections my_video.toml --apply --presets
```

## Environment variables

| Variable | Effect |
|---|---|
| `EZMVM_FFMPEG` | Use this FFmpeg binary instead of the bundled one |
| `EZMVM_CACHE_DIR` | Where clip details, thumbnails and the render cache live |
| `EZMVM_RENDER_CACHE_GB` | Render cache size limit in GB (default 10; 0 turns it off) |
| `EZMVM_PATTERNS` | Your patterns library file |

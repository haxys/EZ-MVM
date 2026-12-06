# Troubleshooting

Start with `ezmvm doctor` (`./ezmvm.sh doctor`, or `ezmvm.cmd doctor` on Windows). It prints the Python and
FFmpeg in use, whether the GUI toolkit is installed, and every plugin that loaded.

## Installing and starting

**The app doesn't start on Linux.** Minimal systems can lack libraries Qt needs: install
`libegl1 libxkbcommon0 libfontconfig1` from your package manager.

**"GUI: not installed".** Re-run the install script, or `uv sync --extra gui`.

**"FFmpeg not found".** Re-run the install script, or set `EZMVM_FFMPEG` to an `ffmpeg` binary. The same
variable lets you use a different FFmpeg than the bundled one.

**A plugin you installed doesn't show up.** It must be installed into EZ-MVM's own environment
(`uv pip install -e path/to/plugin` from the EZ-MVM folder) and declare an entry point; `ezmvm plugins`
then lists it. See [Writing plugins](../developer/plugins.md).

## Project files

**"Unknown setting(s) in [...]" or "Unknown section(s)".** Every key is checked, so a typo is an error.
Compare with [Project files](project-file.md) or a fresh `ezmvm init`.

**The render refuses to start.** Before rendering, the project is checked and every problem is listed in
plain words: no song or song not found, no clips, a clip or intro file not found, sections not in time
order, an odd output width or height, `every` below 1, or an unknown time signature. An animatic needs only
the song: missing clips, intro and watermark become placeholders.

## Beats and timing

**The cuts are off the beat, or "No clear beat found".** Try another detector (`[beats] detector`), set the
tempo yourself with the `fixed` detector (`options = { bpm = 128, first_beat = 0.42 }`) or a section's
`bpm`, or play the song in the Timeline and **tap tempo** (T) to set a section's BPM and phase by ear.
`ezmvm beats song.mp3` shows what the detector finds.

**The beats are a little early or late, or drift after a pause or a change.** Add a **key beat** (K in the
Timeline) where a beat really lands, and nudge it with [ and ] until the cuts hit: everything from there to
the next key beat lines up to it. The first key beat is beat 1 of bar 1. See [Key beats](gui.md#timeline).

**The beats stick to a syncopated drum instead of the real beat.** The detector follows hits, and when
the loudest hits are off the beat (a syncopated kick, with the beat on a quiet or missing cymbal) its beats
get pulled onto them, even after a key beat. Tick **Steady beats** in the Timeline (`[beats] grid =
"steady"`, or `ezmvm keybeats PROJECT --steady`) and put a key beat on a real beat: the beats are then
spaced evenly from it at the song's tempo. A second key beat near the end pins the tempo exactly. See
[Steady beats](gui.md#timeline).

**Tap tempo doesn't seem to change anything.** It sets the tempo and phase of the section under the
playhead only, a tap within 4% of the detected tempo takes the detected tempo, and a key beat in the
section re-phases it. So when the detector already had the tempo right, tapping changes little. To keep
beats off the drum, use **Steady beats** instead.

**The bars count from the wrong beat.** Put a key beat on the real "one" (K in the Timeline): the first key
beat is always bar 1. Without one, bars count from the first section that starts on a beat and holds at
least a bar, and run on from there, so start that section on a "one". When the song starts on a pickup,
Suggest sections adds a short `Lead-in` section for it, and its end is the first beat.

**A bar ends a beat late after a quiet spot.** Missed beats in a steady tempo are filled in automatically
(see [Missed beats](gui.md#timeline)). If the gap isn't filled, the beat around it shifted or the tempo
changed there: put a key beat on the first real beat after the gap.

**The `librosa` detector fails.** It's optional: `uv sync --extra gui --extra librosa`.

## Clips

**Scene clips start late or carry frames of the next scene.** That's `--fast` (stream copy) snapping cuts to
keyframes. Split again without it.

**A cut was missed.** Double-click the clip and split it by hand; see
[Preparing clips](clips.md#missed-a-cut).

**A clip's sound is missing.** Clips without an audio stream are skipped with a warning in the log.

**Thumbnails or clip lengths look stale.** Press **Re-detect beats** at the bottom of the window, which rebuilds the
cached analysis.

## Rendering

**Re-renders are fast, but I want a clean one.** `ezmvm cache --clear` empties the render cache.
`ezmvm cache` shows where it lives and how big it is. It drops the least recently used pieces past 10 GB;
set `EZMVM_RENDER_CACHE_GB` to change that (0 turns it off).

**Something looks wrong in the output.** `ezmvm render --keep-temp` keeps the intermediate files and logs
where they are; `ezmvm timeline P --with-clips` prints exactly what plays in every slot.

**"Invalid value NaN for volume" in the log.** Harmless FFmpeg start-up noise from the volume filter.

## Export

**"OpenTimelineIO is not installed".** It has no ready-made package for Intel Macs. Try
`uv pip install opentimelineio`.

**Clips in Kdenlive play at normal speed, or the frame size is wrong.** Kdenlive's importer ignores clip speed
and takes the frame size from the footage. See [Export](export.md#what-doesnt) for everything that doesn't
carry over.

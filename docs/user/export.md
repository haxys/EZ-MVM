# Export to Kdenlive (and other editors)

`ezmvm export my_video.toml` (or **Export to editor…** in the app) writes the resolved timeline as an
[OpenTimelineIO](https://opentimeline.io) file (`.otio`), next to the video by default. Open it in
**Kdenlive 25.04 or later** with *File > Import > OpenTimelineIO*; DaVinci Resolve reads it too.

```sh
ezmvm export my_video.toml              # my_video.otio next to the output video
ezmvm export my_video.toml -o cut.otio  # somewhere else
ezmvm export --list                     # the formats installed
```

Exporters are plugins, so other formats can be added later.

## What carries over

- Every cut, in-point and shot length, on the output's frame grid.
- The song on its own audio track, trimmed to the project's audio window; clips' own sound (where a slot
  plays it) on audio tracks below.
- Fades and dissolves as cross-dissolves (Kdenlive "mixes"), timed as rendered: the new shot fades in from
  the cut.
- Section starts as timeline guides, named and colored like the sections.
- Placeholder slots as solid color clips with their label (Kdenlive only; other editors show missing media).
- The intro clip or logo image at the start, with everything after it moved along.

## What doesn't

The format (or Kdenlive's importer) has no place for these:

- **Multi-panel layouts.** Each panel is a full-frame clip on its own video track (V1, V2, V3...), and higher
  tracks cover lower ones. The biggest or most central panel goes on the top track, so each shot still shows
  its main picture. A guide at each such shot says which panel is on which track ("triptych: left = a.mp4 on
  V1, ..."), to position and crop them in the editor.
- Other transitions (wipes, slides, layout transitions, panel swaps) become plain cross-dissolves.
- Speed: beat-sync speed changes and speed ramps are written as clip speed (ramps at their average), but
  Kdenlive's importer ignores clip speed, so clips there play at normal speed.
- Shot effects, overlays (the watermark), credits, the logo opener's fades and background, the song's
  fade-out, clip sound levels and ducking.
- The frame size: Kdenlive takes it from the footage, so check *Project > Project Settings*.

The command (and the app) lists what a given project lost after each export.

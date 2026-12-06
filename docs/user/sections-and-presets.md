# Suggested sections and style presets

## Suggest sections

Rather than marking sections by ear, let the app find them: **Suggest sections…** on the Timeline tab (or
`ezmvm sections project.toml`) measures every bar of the song (loudness, brightness, how busy it is, its
timbre and which notes play), marks a boundary where the music stops resembling what came before, and snaps
it to a 4- or 8-bar phrase.

Sections that sound alike share a letter and a color (`A1`, `B1`, `A2`...), and each gets an energy level,
low, mid or high, relative to the rest of the song. It doesn't guess at "verse" or "chorus": repetition and
energy can be measured, song-part names can't.

Review the list, tune the settings, then **Apply**:

| Setting | CLI | Default | Effect |
|---|---|---|---|
| Phrase length | `--phrase {4,8}` | 4 | Snap boundaries to N-bar phrases |
| Shortest section | `--min-bars` | 8 | Shortest section, in bars |
| Sensitivity | `--sensitivity` | 0.5 | 0-1; higher finds more boundaries |
| Repeat similarity | `--similarity` | 0.75 | 0-1; how alike sections must sound to share a letter |

Applying replaces the sections, keeping their tempo, layout, transitions, effects and variety settings.
Pinned shots are dropped (Undo brings everything back). Drag boundaries, rename or delete sections afterwards
as usual, and correct a section's repeat group or energy in its panel. From the CLI, `--apply` writes them
into the project file (add `--force` if that drops pinned shots).

When the song starts on a pickup, the beats before the first downbeat get a short `Lead-in` section (its end is the song's first beat, see [key beats](gui.md#timeline)), so every
other section counts its bars from a real "one".

In the project file, a section's repeat group and energy are `group = "A"` and `energy = "high"`.

## Section style presets

Suggest sections can also give each section a ready-made look for its energy (tick **Style each section with
a preset for its energy**, on by default; CLI: `ezmvm sections project.toml --apply --presets`).

Low-energy sections get slow cuts and single pictures with soft transitions; mid ones bar-length cuts, wipes
and split screens; high ones fast cuts, triptychs, flashes and beat pulses. Every repeat of a group shares its
preset (the second A looks like the first); auto-fill may reuse the earlier repeats' clips, but shows other
parts of them. Groups at the same energy get different presets where possible. Picks follow the project's
seed.

A preset just fills in the section's own settings (pace, layout, pattern, transitions, effects, varied
layouts, lengths and syncopation), so you can edit them afterwards. The preset's name is kept on the section
(`preset = "Rapid fire"`) only as a label. Pick another preset for a whole group in the section's panel
(**Style preset**).

| Preset | Energy | Style |
|---|---|---|
| Slow burn | low | Long full-frame shots joined by crossfades |
| Drift | low | Unhurried shots with soft wipes and the odd mirrored frame |
| Afterglow | low/mid | Full-frame shots that dip through black |
| Groove | mid | A cut every bar, mixed shot lengths, wipes and split screens |
| Side by side | mid | Two halves; one side swaps to a new clip each bar |
| Build | mid/high | Panels join one by one (single, split, triptych) and collapse back |
| Rapid fire | high | Hard cuts every two beats, quick bursts, a pulse on every bar |
| Triptych drive | high | Three panels; the centre plays on while the sides take turns, pulsing on every bar |
| Flash | high | White flashes and zooms between triptychs, mirrors and quick cuts |

From the CLI:

```sh
ezmvm presets --list                       # the presets
ezmvm presets project.toml                 # show the picks
ezmvm presets project.toml --apply         # write them into the project
ezmvm presets project.toml --seed 7        # other picks
ezmvm presets project.toml --set "B=Rapid fire" --apply   # one group by name ("B=" clears it)
```

The built-ins live in `src/ezmvm/data/section_presets.toml`.

"""Command-line interface. Every command is a thin wrapper over the same core the GUI uses."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .storage import load_project, save_project
from . import __version__
from .choreography import AudioSettings, Project
from .storage import TEMPLATE
from .media import Cancelled, FFmpegError, ffmpeg_exe
from .plugins import GROUPS, default_registry


def _progress_printer():
    last = [-1]

    def show(p):
        pct = int(p.fraction * 100)
        if pct != last[0]:
            last[0] = pct
            bar = "#" * (pct // 4)
            sys.stderr.write(f"\r[{bar:<25}] {pct:3d}%  {p.stage:<8}")
            sys.stderr.flush()
            if pct == 100:
                sys.stderr.write("\n")
    return show


def cmd_render(args) -> int:
    from .render import Renderer

    project = load_project(args.project)
    if args.output:
        project.output.path = str(Path(args.output).resolve())
    Renderer(project, on_progress=_progress_printer(), keep_temp=args.keep_temp).render()
    return 0


def cmd_animatic(args) -> int:
    from .render import Renderer

    project = load_project(args.project)
    if args.output:
        project.animatic.path = str(Path(args.output).resolve())
    if args.with_clips:
        project.animatic.use_clips = True
    Renderer(project, animatic=True, on_progress=_progress_printer(), keep_temp=args.keep_temp).render()
    return 0


def cmd_timeline(args) -> int:
    from .render import Renderer
    from .timeline import describe

    from .timeline.fit import misfits

    project = load_project(args.project)
    tl = Renderer(project, animatic=not args.with_clips).timeline()
    print(describe(tl))
    for problem in misfits(tl):
        print(f"invalid: {problem}", file=sys.stderr)
    return 0


def cmd_export(args) -> int:
    from .app import default_export_path, export_project, exporter_for, exporters

    if args.list:
        for ex in exporters():
            why = ex.unavailable()
            print(f"{ex.name:<8} {ex.suffix:<8} {ex.description}" + (f"  [unavailable: {why}]" if why else ""))
        return 0
    if not args.project:
        print("error: give a project file (or --list)", file=sys.stderr)
        return 2
    project = load_project(args.project)
    out = Path(args.output) if args.output else default_export_path(project, exporter_for(Path(), args.format))
    result = export_project(project, out.resolve(), args.format)
    print(result.message())
    return 0


def cmd_beats(args) -> int:
    from .song import analyse_song
    from .timeline.beat_grid import STEADY, song_beats, song_tempo

    if args.project:
        project = load_project(args.project)
    elif args.audio:
        project = Project(audio=AudioSettings(path=str(Path(args.audio).resolve())))
        project.beats.detector = args.detector
    else:
        print("error: give an audio file or --project", file=sys.stderr)
        return 2
    project.beats.key_beats += list(args.key_beat or [])
    if args.steady:
        project.beats.grid = STEADY
    if args.bpm is not None:
        project.beats.bpm = args.bpm or None
    song = analyse_song(project)
    beats, keys = song_beats(project, song.beats, song.duration)
    duration = song.duration
    if song.bpm is not None:
        print(f"{len(beats)} beats in {duration:.1f}s, ~{song.bpm:.1f} BPM detected")
    else:
        print(f"{len(beats)} beats found in {duration:.1f}s")
    if project.beats.grid == STEADY and (tempo := song_tempo(project, song.beats)):
        print(f"Steady grid at {tempo:.2f} BPM" + (" (set)" if project.beats.bpm else " (fitted)"))
    if keys:
        print(f"First beat {keys[0]:.3f}s; key beats: " + ", ".join(f"{k:.3f}" for k in keys))
    if args.list:
        print("\n".join(f"{b:.3f}" for b in beats))
    return 0


def cmd_keybeats(args) -> int:
    from . import edit
    from .song import audio_window
    from .timeline.beat_grid import DETECTED, STEADY
    from .timeline.key_beats import key_beats, lead_in_end

    project = load_project(args.project)
    changes = bool(args.add or args.remove or args.move or args.clear)
    if args.steady or args.detected or args.bpm is not None:
        if args.steady or args.detected:
            project.beats.grid = STEADY if args.steady else DETECTED
        if args.bpm is not None:
            project.beats.bpm = args.bpm or None
        if not changes:
            save_project(project, args.project)
    if changes:
        duration = audio_window(project)[2]
        if args.clear:
            project.beats.key_beats = []
        for t in args.remove or []:
            if not edit.remove_key_beat(project, t):
                print(f"No key beat at {t:.3f}s to remove" + (" (the lead-in's end stays one: move it instead)"
                                                              if lead_in_end(project) == t else ""))
        for old, new in args.move or []:
            i = edit.key_beat_near(project, old)
            if i is None:
                print(f"No key beat at {old:.3f}s to move")
            else:
                edit.move_key_beat(project, i, new, duration)
        for t in args.add or []:
            edit.add_key_beat(project, t, duration)
        save_project(project, args.project)
    keys = key_beats(project)
    end = lead_in_end(project)
    tempo = f" at {project.beats.bpm:g} BPM" if project.beats.bpm else " at the detected tempo"
    print("Beat grid: steady from the key beats" + tempo if project.beats.grid == STEADY
          else "Beat grid: detected beats, lined up to the key beats")
    if not keys:
        print("No key beats: the first beat detected is the first beat.")
    for k in keys:
        note = "  (first beat" + (", end of the lead-in" if end is not None and abs(k - end) < 1e-6 else "") + ")" \
            if k == keys[0] else ""
        print(f"{k:.3f}{note}")
    return 0


def cmd_sections(args) -> int:
    from .app import SUGGESTION_COLUMNS, suggestion_rows
    from .edit import apply_section_suggestions, pinned_shot_count
    from .song import SectionOptions, suggest_song_sections

    project = load_project(args.project)
    opts = SectionOptions(phrase=args.phrase, min_bars=args.min_bars, sensitivity=args.sensitivity,
                          similarity=args.similarity)
    suggestions = suggest_song_sections(project, options=opts)
    rows = [SUGGESTION_COLUMNS, *suggestion_rows(suggestions)]
    widths = [max(len(r[i]) for r in rows) for i in range(len(SUGGESTION_COLUMNS))]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip())
    if not args.apply:
        print("\nThese are suggestions. Add --apply to write them into the project file.")
        return 0
    pinned = pinned_shot_count(project)
    if pinned and not args.force:
        print(f"\nNot applied: the project has {pinned} pinned shot(s), which new sections would drop. "
              "Add --force to apply anyway.", file=sys.stderr)
        return 1
    apply_section_suggestions(project, suggestions)
    if args.presets:
        from .presets import apply_presets
        _print_picks(apply_presets(project))
    save_project(project, args.project)
    print(f"\nWrote {len(suggestions)} sections to {args.project}.")
    return 0


def _print_picks(picks) -> None:
    print()
    for group, preset in picks.items():
        print(f"{group}: {preset.name} ({preset.summary()})")


def cmd_presets(args) -> int:
    from . import presets as ps

    if args.list or not args.project:
        for p in ps.builtin_presets():
            print(f"{p.name:<16} {'/'.join(p.energy):<9} {p.summary()}")
            if p.description:
                print(f"{'':<27}{p.description}")
        return 0
    project = load_project(args.project)
    if args.set:
        group, _, name = args.set.partition("=")
        idx = [i for i, s in enumerate(project.sections) if s.group == group.strip().upper()]
        if not idx:
            print(f"No section is in repeat group '{group}'.", file=sys.stderr)
            return 1
        ps.apply_preset_to_group(project, idx[0], name.strip() or None)
        save_project(project, args.project)
        print(f"Group {group.strip().upper()}: {name.strip() or 'style cleared'} ({len(idx)} section(s)).")
        return 0
    if not any(s.group and s.energy for s in project.sections):
        print("No section has a repeat group and energy yet. Run `ezmvm sections PROJECT --apply` first, "
              "or set them in the timeline editor.", file=sys.stderr)
        return 1
    seed = args.seed
    if args.apply:
        picks = ps.apply_presets(project, seed=seed)
        _print_picks(picks)
        save_project(project, args.project)
        print(f"\nStyled {sum(1 for s in project.sections if s.group in picks)} sections in {args.project}.")
        return 0
    picks = ps.assign_presets(project, seed=seed)
    for sec in project.sections:
        pick = picks.get(sec.group or "")
        print(f"{sec.name:<14} {sec.energy or '—':<5} {pick.name if pick else '(unchanged)'}")
    print("\nAdd --apply to write these styles into the project file.")
    return 0


def cmd_split(args) -> int:
    from .scenes import SplitOptions, batch_split

    det_opts = {k: v for k, v in (("sensitivity", args.sensitivity), ("threshold", args.threshold),
                                  ("min_score", args.min_score)) if v is not None}
    opts = SplitOptions(detector=args.detector, detector_options=det_opts, min_length=args.min_length,
                        accurate=not args.fast,
                        recursive=args.recursive, overwrite=args.overwrite, dry_run=args.dry_run)
    last = [""]

    def show(frac: float, msg: str) -> None:
        line = f"\r[{'#' * int(frac * 25):<25}] {int(frac * 100):3d}%  {msg[:60]:<60}"
        if line != last[0]:
            last[0] = line
            sys.stderr.write(line)
            sys.stderr.flush()

    results = batch_split(args.input, args.output, opts, on_progress=show)
    sys.stderr.write("\n")
    if not results:
        print(f"No videos found in {args.input}" + ("" if args.recursive else " (use -r for sub-folders)"))
        return 0
    failed = 0
    for r in results:
        name = r.source.name
        if r.error:
            failed += 1
            print(f"{name}: FAILED: {r.error}")
        elif r.skipped:
            print(f"{name}: skipped ({r.skipped})")
        else:
            n = len(r.cuts) + 1
            what = f"{n} scene{'s' if n != 1 else ''}"
            dropped = f", {r.dropped} too short to keep" if r.dropped else ""
            print(f"{name}: {what}" + ("" if args.dry_run else f", {len(r.clips)} clips written{dropped}"))
            if args.dry_run and r.cuts:
                print("  cuts at " + ", ".join(f"{t:.2f}s" for t in r.cuts))
    return 1 if failed else 0


def cmd_cut(args) -> int:
    """Cut one clip at chosen times; with --project, its parts replace it in that project's clip list."""
    from .choreography import Clip
    from .edit import project_path
    from .scenes import cut_clip

    parts = cut_clip(args.clip, args.at, options=accurate_options(args))
    print("Wrote " + ", ".join(p.name for p in parts))
    if args.project:
        project = load_project(args.project)
        target = str(Path(args.clip).resolve())
        i = next((k for k, c in enumerate(project.clips) if str(project.resolve(c.path)) == target), None)
        clip = project.clips[i] if i is not None else Clip(project_path(project, args.clip))
        new = clip.parts(args.at, [project_path(project, str(p)) for p in parts])
        if i is None:
            project.clips.extend(new)
        else:
            project.clips[i:i + 1] = new
        save_project(project, args.project)
        print(f"Replaced it with its parts in {args.project}.")
    return 0


def accurate_options(args):
    from .scenes import SplitOptions
    return SplitOptions(accurate=not args.fast)


def cmd_clipbeats(args) -> int:
    """Suggest visual beats for clips; with --project, write them into that project's clip list."""
    from .clip_analysis import analyse_clip, make_detector
    from .clipsync import merge_beats
    from .choreography import Clip
    from .edit import project_path

    opts = {k: v for k, v in (("sensitivity", args.sensitivity), ("min_gap", args.min_gap)) if v is not None}
    project = load_project(args.project) if args.project else None
    for clip_path in args.clips:
        _curve, beats = analyse_clip(clip_path, make_detector(args.detector, **opts))
        print(f"{Path(clip_path).name}: {len(beats)} beat{'s' if len(beats) != 1 else ''}"
              + (": " + ", ".join(f"{b:.2f}" for b in beats) if beats else ""))
        if project is not None:
            target = str(Path(clip_path).resolve())
            clip = next((c for c in project.clips if str(project.resolve(c.path)) == target), None)
            if clip is None:
                clip = Clip(project_path(project, clip_path))
                project.clips.append(clip)
            clip.beats = beats if args.replace else merge_beats(clip.beats, beats)
    if project is not None:
        save_project(project, args.project)
        print(f"Saved the beats to {args.project}. Review them in the app (Music & clips > Mark beats).")
    return 0


def cmd_plugins(args) -> int:
    reg = default_registry()
    for group in GROUPS:
        print(f"{group}:")
        for name, desc in reg.describe(group):
            print(f"  {name:<16} {desc}")
    for err in reg.load_errors:
        print(f"warning: {err}", file=sys.stderr)
    return 0


def cmd_effects(args) -> int:
    """Every installed shot effect with its options, read from the plugins' own `params`."""
    reg = default_registry()
    names = [args.name] if args.name else reg.names("effects")
    for name in names:
        cls = reg.get("effects", name)
        print(f"{name}: {cls.description}")
        for prm in getattr(cls, "params", ()):
            if prm.choices:
                allowed = " | ".join(map(str, prm.choices))
            elif isinstance(prm.default, bool):
                allowed = "true | false"
            else:
                allowed = f"{prm.lo:g}..{prm.hi:g}" if prm.lo is not None and prm.hi is not None else "number"
            default = f'"{prm.default}"' if isinstance(prm.default, str) else str(prm.default).lower()
            print(f"  {prm.key:<10} = {default:<10} {allowed:<26} {prm.label}. {prm.help}")
        example = ", ".join([f'type = "{name}"'] + [
            f'{prm.key} = "{prm.default}"' if isinstance(prm.default, str) else f"{prm.key} = {str(prm.default).lower()}"
            for prm in getattr(cls, "params", ())[:2]])
        print(f"  e.g. effects = [{{ {example} }}]\n")
    return 0


def cmd_patterns(args) -> int:
    from . import patterns as pt
    from .choreography import Project

    if args.where:
        print(pt.library_path())
        return 0
    project = load_project(args.project) if args.project else Project()
    reg = default_registry()
    for name, a in pt.available(project).items():
        steps = " > ".join(f"{st.layout} {st.bars:g}" for st in a.pattern.steps)
        print(f"{name:<32} [{a.source}] x{a.pattern.weight:g}  {steps}")
        if a.pattern.description:
            print(f"{'':<34}{a.pattern.description}")
        for problem in pt.check(a.pattern, reg):
            print(f"  warning: {problem}", file=sys.stderr)
    return 0


def cmd_cache(args) -> int:
    from . import render_cache as rc

    if args.clear:
        print(f"Freed {rc.clear() / 1024**2:.0f} MB")
        return 0
    limit = rc.limit_bytes()
    state = f"limit {limit / 1024**3:g} GB" if limit else "off (EZMVM_RENDER_CACHE_GB=0)"
    print(f"{rc.folder()}: {rc.size_bytes() / 1024**2:.0f} MB, {state}")
    return 0


def cmd_init(args) -> int:
    path = Path(args.project)
    if path.exists() and not args.force:
        print(f"{path} already exists (use --force to overwrite)", file=sys.stderr)
        return 1
    path.write_text(TEMPLATE, encoding="utf-8")
    print(f"Wrote {path}. Edit it, then run: ezmvm render {path}")
    return 0


def cmd_gui(args) -> int:
    from .gui.app import main as gui_main
    return gui_main([args.project] if args.project else [])


def cmd_doctor(args) -> int:
    print(f"ezmvm {__version__}, Python {sys.version.split()[0]}")
    print(f"ffmpeg: {ffmpeg_exe()}")
    try:
        import PySide6
        print(f"GUI: PySide6 {PySide6.__version__}")
    except ImportError:
        print("GUI: not installed (run the install script, or: uv sync --extra gui)")
    return cmd_plugins(args)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ezmvm", description="EZ Music Video Maker")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("render", help="render a project file to video")
    p.add_argument("project")
    p.add_argument("-o", "--output", help="override the output path")
    p.add_argument("--keep-temp", action="store_true", help="keep intermediate files for debugging")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("animatic", help="render a quick low-res preview with color fields instead of footage")
    p.add_argument("project")
    p.add_argument("-o", "--output", help="override the output path")
    p.add_argument("--with-clips", action="store_true", help="show real footage where it exists")
    p.add_argument("--keep-temp", action="store_true", help="keep intermediate files for debugging")
    p.set_defaults(func=cmd_animatic)

    p = sub.add_parser("timeline", help="print the resolved sections, shots and transitions")
    p.add_argument("project")
    p.add_argument("--with-clips", action="store_true", help="resolve footage as the final render would")
    p.set_defaults(func=cmd_timeline)

    p = sub.add_parser("export", help="export the timeline for another editor (OpenTimelineIO: Kdenlive, Resolve)",
                       description="Write the resolved timeline (cuts, in-points, the song, dissolves, section "
                                   "guides) as another editor's project. In Kdenlive 25.04+: File > Import > "
                                   "OpenTimelineIO. Prints what the format could not carry over.")
    p.add_argument("project", nargs="?")
    p.add_argument("-o", "--output", help="file to write (default: next to the video, e.g. video.otio)")
    p.add_argument("-f", "--format", help="exporter name (default: from the output's extension, else otio)")
    p.add_argument("--list", action="store_true", help="list the export formats")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("beats", help="detect beats in an audio file (or a project's song)",
                       description="Detect beats, lined up to any key beats (the first key beat is beat 1).")
    p.add_argument("audio", nargs="?")
    p.add_argument("-d", "--detector", default="spectral")
    p.add_argument("--project", help="use this project's song window, detector, lead-in and key beats")
    p.add_argument("-k", "--key-beat", type=float, action="append", metavar="SECONDS",
                   help="a time a beat is known to land on (repeatable); the first is beat 1")
    p.add_argument("--list", action="store_true", help="print every beat time")
    p.add_argument("--steady", action="store_true",
                   help="space the beats evenly from the key beats instead of following the detected hits")
    p.add_argument("--bpm", type=float, metavar="BPM", help="tempo for --steady (default: fitted; 0 = fitted)")
    p.set_defaults(func=cmd_beats)

    p = sub.add_parser("keybeats", help="list, add, move or remove a project's key beats; set the beat grid",
                       description="Key beats line the detected beats up with the song: the first is beat 1 of "
                                   "bar 1 (a Lead-in section ends on it), later ones re-align the grid where the "
                                   "song pauses or shifts. Each forces a cut. Times are seconds from the start of "
                                   "the song window.")
    p.add_argument("project")
    p.add_argument("--add", type=float, action="append", metavar="SECONDS")
    p.add_argument("--remove", type=float, action="append", metavar="SECONDS")
    p.add_argument("--move", type=float, nargs=2, action="append", metavar=("FROM", "TO"),
                   help="nudge a key beat, e.g. --move 12.40 12.43")
    p.add_argument("--clear", action="store_true", help="remove every key beat set by hand")
    grid = p.add_mutually_exclusive_group()
    grid.add_argument("--steady", action="store_true",
                      help="steady grid: beats evenly spaced from the key beats at the song's tempo, wherever the "
                           "detected hits fall (for a quiet or syncopated beat)")
    grid.add_argument("--detected", action="store_true", help="follow the detected beats again (the default)")
    p.add_argument("--bpm", type=float, metavar="BPM",
                   help="the song's tempo for the steady grid (0 = fit it to the detected beats)")
    p.set_defaults(func=cmd_keybeats)

    p = sub.add_parser("sections", help="suggest the song's sections (where it changes, what repeats, energy)",
                       description="Find where the music changes, snapped to 4- or 8-bar phrases. Sections that "
                                   "sound alike share a letter (A1, B1, A2...), and each gets an energy level "
                                   "(low, mid, high) relative to the rest of the song. Prints suggestions; "
                                   "--apply replaces the project's sections with them (keeping their settings).")
    p.add_argument("project")
    p.add_argument("--phrase", type=int, choices=(4, 8), default=4, help="snap boundaries to N-bar phrases (default 4)")
    p.add_argument("--min-bars", type=int, default=8, help="shortest section in bars (default 8)")
    p.add_argument("--sensitivity", type=float, default=0.5, help="0-1, higher finds more boundaries (default 0.5)")
    p.add_argument("--similarity", type=float, default=0.75,
                   help="0-1, how alike sections must sound to share a letter (default 0.75)")
    p.add_argument("--apply", action="store_true", help="write the sections into the project file")
    p.add_argument("--force", action="store_true", help="with --apply: even if it drops pinned shots")
    p.add_argument("--presets", action="store_true",
                   help="with --apply: also style each section with a preset for its energy (see `ezmvm presets`)")
    p.set_defaults(func=cmd_sections)

    p = sub.add_parser("presets", help="style sections with presets picked by energy and repeat group",
                       description="Each repeat group (A, B...) gets a style preset made for its energy level: "
                                   "pace, layouts, transitions, effects. Repeats of a group share a preset "
                                   "(with different clips); groups at the same energy get different ones. "
                                   "Picks follow the project's seed. Without --apply, shows the picks.")
    p.add_argument("project", nargs="?")
    p.add_argument("--list", action="store_true", help="list the presets")
    p.add_argument("--apply", action="store_true", help="write the styles into the project file")
    p.add_argument("--seed", help="pick with this seed instead of the project's (try another for other picks)")
    p.add_argument("--set", metavar="GROUP=PRESET",
                   help="give one repeat group a preset by name, e.g. --set \"B=Rapid fire\" (B= clears it)")
    p.set_defaults(func=cmd_presets)

    p = sub.add_parser("split", help="split every video in a folder into one clip per scene",
                       description="Detect the hard cuts already in each video in INPUT and write each scene "
                                   "as its own clip in OUTPUT (which must be a different folder). Clips are "
                                   "named <video>_scene001.mp4 and so on; OUTPUT/scenes.csv records where each "
                                   "came from. Videos already split are skipped, so an interrupted run resumes.")
    p.add_argument("input", help="folder of source videos")
    p.add_argument("output", help="folder for the clips (created if missing)")
    p.add_argument("-d", "--detector", default="adaptive", help="scene detector plugin (default: adaptive)")
    p.add_argument("-s", "--sensitivity", type=float,
                   help="adaptive, 0.5-10: higher finds more (and subtler) cuts, lower only the clearest (default 2)")
    p.add_argument("--threshold", type=float,
                   help="adaptive, advanced: the raw ratio a change must beat nearby frames by "
                        "(overrides --sensitivity; lower finds more cuts)")
    p.add_argument("--min-score", type=float,
                   help="smallest frame change, 0-255, that can be a cut (overrides --sensitivity; threshold detector: 30)")
    p.add_argument("--min-length", type=float, default=0.6,
                   help="shortest scene in seconds: shorter ones merge into a neighbour and no clip shorter "
                        "than this is saved (default 0.6)")
    p.add_argument("--fast", action="store_true",
                   help="stream-copy instead of re-encoding: much faster and lossless, but cuts snap to the "
                        "next keyframe, so clips can start late")
    p.add_argument("-r", "--recursive", action="store_true", help="include sub-folders (mirrored in OUTPUT)")
    p.add_argument("--overwrite", action="store_true", help="redo videos that already have clips in OUTPUT")
    p.add_argument("-n", "--dry-run", action="store_true", help="only report the scenes found; write nothing")
    p.set_defaults(func=cmd_split)

    p = sub.add_parser("cut", help="cut one clip into parts at chosen times (e.g. a scene cut split missed)",
                       description="Cut CLIP at each time AT (seconds) into <clip>_a, <clip>_b, ... next to it. "
                                   "The clip itself is kept. With --project, the parts replace it in that "
                                   "project's clip list, taking its marked beats with them.")
    p.add_argument("clip", help="video clip")
    p.add_argument("at", nargs="+", type=float, help="where to cut, in seconds into the clip")
    p.add_argument("--project", help="replace the clip with its parts in this project file")
    p.add_argument("--fast", action="store_true", help="stream-copy: lossless but cuts snap to keyframes")
    p.set_defaults(func=cmd_cut)

    p = sub.add_parser("clipbeats", help="suggest the visual beats (impacts) in clips",
                       description="Find moments of impact (sudden stops and reversals of movement, flashes) "
                                   "in each clip. These are suggestions: review them in the app. With "
                                   "--project they are added to that project's clips, so the render lines "
                                   "them up with the music's beats.")
    p.add_argument("clips", nargs="+", help="video clips")
    p.add_argument("--project", help="add the beats to this project file's clips")
    p.add_argument("--replace", action="store_true", help="with --project: replace beats instead of adding")
    p.add_argument("-d", "--detector", default="motion", help="visual beat detector plugin (default: motion)")
    p.add_argument("--sensitivity", type=float, help="higher finds more beats (default 1.0)")
    p.add_argument("--min-gap", type=float, help="closest two beats can be, in seconds (default 0.25)")
    p.set_defaults(func=cmd_clipbeats)

    p = sub.add_parser("init", help="write a starter project file")
    p.add_argument("project", nargs="?", default="project.toml")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    sub.add_parser("plugins", help="list installed plugins").set_defaults(func=cmd_plugins)
    p = sub.add_parser("effects", help="list the shot effects and their options (for `effects = [...]`)")
    p.add_argument("name", nargs="?", help="show just this effect")
    p.set_defaults(func=cmd_effects)
    p = sub.add_parser("cache", help="show or clear the render cache (reused shots and segments)")
    p.add_argument("--clear", action="store_true", help="delete everything in it")
    p.set_defaults(func=cmd_cache)
    p = sub.add_parser("patterns", help="list the patterns auto-fill can use ([variety] layouts)")
    p.add_argument("project", nargs="?", help="include this project's own patterns")
    p.add_argument("--where", action="store_true", help="print where your patterns library file lives")
    p.set_defaults(func=cmd_patterns)
    sub.add_parser("doctor", help="check the installation").set_defaults(func=cmd_doctor)

    p = sub.add_parser("gui", help="open the graphical editor")
    p.add_argument("project", nargs="?")
    p.set_defaults(func=cmd_gui)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Cancelled:
        print("Cancelled.", file=sys.stderr)
        return 130
    except (ValueError, FileNotFoundError, FFmpegError, LookupError, RuntimeError) as exc:
        if args.verbose:
            raise
        print(f"error: {exc}", file=sys.stderr)
        return 1

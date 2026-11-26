"""Command-line interface. Every command is a thin wrapper over the same core the GUI uses."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__
from .config import TEMPLATE, AudioSettings, Project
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

    project = Project.load(args.project)
    if args.output:
        project.output.path = str(Path(args.output).resolve())
    Renderer(project, on_progress=_progress_printer(), keep_temp=args.keep_temp).render()
    return 0


def cmd_animatic(args) -> int:
    from .render import Renderer

    project = Project.load(args.project)
    if args.output:
        project.animatic.path = str(Path(args.output).resolve())
    if args.with_clips:
        project.animatic.use_clips = True
    Renderer(project, animatic=True, on_progress=_progress_printer(), keep_temp=args.keep_temp).render()
    return 0


def cmd_timeline(args) -> int:
    from .render import Renderer
    from .timeline import describe

    project = Project.load(args.project)
    print(describe(Renderer(project, animatic=not args.with_clips).timeline()))
    return 0


def cmd_beats(args) -> int:
    from .render import detect_beats

    project = Project(audio=AudioSettings(path=str(Path(args.audio).resolve())))
    project.beats.detector = args.detector
    beats, duration = detect_beats(project)
    if len(beats) > 1:
        import numpy as np
        print(f"{len(beats)} beats in {duration:.1f}s, ~{60 / np.median(np.diff(beats)):.1f} BPM")
    else:
        print(f"{len(beats)} beats found in {duration:.1f}s")
    if args.list:
        print("\n".join(f"{b:.3f}" for b in beats))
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

    p = sub.add_parser("beats", help="detect beats in an audio file")
    p.add_argument("audio")
    p.add_argument("-d", "--detector", default="spectral")
    p.add_argument("--list", action="store_true", help="print every beat time")
    p.set_defaults(func=cmd_beats)

    p = sub.add_parser("init", help="write a starter project file")
    p.add_argument("project", nargs="?", default="project.toml")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    sub.add_parser("plugins", help="list installed plugins").set_defaults(func=cmd_plugins)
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

"""Rules a project must satisfy before it can be rendered, as plain-language problems for the user."""

from __future__ import annotations

from ..grid import GRIDS, SUBDIVISIONS, parse_meter
from .model import ALIGNMENTS, CREDITS_PLACEMENTS, ENERGY_LEVELS, Project, credits_background_image


def problems(project: Project, animatic: bool = False) -> list[str]:
    """Everything that stops the project rendering (empty if it looks renderable).

    Animatics only need the song: missing clips, intro and watermark become placeholders.
    """
    out: list[str] = []
    if not project.audio.path:
        out.append("No audio track set.")
    elif not project.resolve(project.audio.path).exists():
        out.append(f"Audio file not found: {project.audio.path}")
    if not animatic:
        if not project.clips and not project.has_explicit_footage():
            out.append("Add at least one video clip.")
        for c in project.clips:
            if not project.resolve(c.path).exists():
                out.append(f"Clip not found: {c.path}")
        for sec in project.sections:
            for sh in sec.shots:
                for sl in sh.slots:
                    if sl.clip and not project.resolve(sl.clip).exists():
                        out.append(f"Clip not found: {sl.clip} (section '{sec.name}')")
        if project.intro and not project.resolve(project.intro.path).exists():
            out.append(f"Intro clip not found: {project.intro.path}")
    starts = [sec.start for sec in project.sections]
    if starts != sorted(starts):
        out.append("Sections must be listed in time order.")
    if project.output.width % 2 or project.output.height % 2:
        out.append("Output width and height must be even numbers.")
    if project.beats.every < 1:
        out.append("beats.every must be at least 1.")
    for where, ts in [("beats", project.beats.time_signature)] + [
            (f"section '{sec.name}'", sec.time_signature) for sec in project.sections if sec.time_signature]:
        try:
            parse_meter(ts)
        except ValueError as exc:
            out.append(f"{exc} ({where}).")
    if project.beats.grid not in GRIDS:
        out.append('beats.grid must be "detected" or "steady".')
    if project.beats.bpm is not None and not 20 <= project.beats.bpm <= 400:
        out.append("beats.bpm must be between 20 and 400.")
    if project.beats.subdivision not in SUBDIVISIONS:
        out.append("beats.subdivision must be 1, 2, 3 or 4.")
    for sec in project.sections:
        for sh in sec.shots:
            if sh.beats is not None and sh.beats <= 0:
                out.append(f"Shot lengths must be more than 0 beats (section '{sec.name}').")
    for sec in project.sections:
        if sec.energy is not None and sec.energy not in ENERGY_LEVELS:
            out.append(f"Section energy must be low, mid or high (section '{sec.name}').")
    if not 0 <= project.audio.duck <= 1:
        out.append("audio.duck must be between 0 and 1.")
    for sec in project.sections:
        for sh in sec.shots:
            for sl in sh.slots:
                if sl.volume is not None and not 0 <= sl.volume <= 4:
                    out.append(f"Slot volume must be between 0 and 4 (section '{sec.name}').")
                if sl.align is not None and sl.align not in ALIGNMENTS:
                    out.append(f"Slot align must be left, center or right (section '{sec.name}').")
    if project.credits:
        cr = project.credits
        if cr.placement not in CREDITS_PLACEMENTS:
            out.append(f"credits.placement must be one of: {', '.join(CREDITS_PLACEMENTS)}.")
        if cr.duration < 0:
            out.append("credits.duration can't be negative (0 = auto).")
        if not 0 <= cr.dim <= 1:
            out.append("credits.dim must be between 0 and 1.")
        image = credits_background_image(project)
        if not animatic and image and not image.exists():
            out.append(f"Credits background image not found: {cr.background}")
    if not 0 <= project.clip_sync.max_speed <= 0.5:
        out.append("clip_sync.max_speed must be between 0 and 0.5.")
    return out

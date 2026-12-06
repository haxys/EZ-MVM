"""What the Timeline tab's inspector says about a shot and its slots, without widgets."""

from __future__ import annotations

from ..choreography import Project
from ..edit import beats_in
from ..grid import format_beats
from ..timeline import Timeline
from ..timeline.model import Slot


def clock(t: float) -> str:
    """Seconds as m:ss, or m:ss.s when not a whole second."""
    return f"{int(t // 60)}:{t % 60:04.1f}" if t % 1 else f"{int(t // 60)}:{int(t % 60):02d}"


def shot_summary(tl: Timeline, index: int) -> str:
    """One line on the shot: where it is, how long, the transition out, and whether it is pinned."""
    shot = tl.shots[index]
    state = "pinned" if shot.spec_index is not None else "generated (editing pins it)"
    trans = f", then {shot.transition} ({shot.transition_duration:.2f}s)" if shot.transition else ""
    return (f"{tl.sections[shot.section].name}: {clock(shot.start)} to {clock(shot.end)} "
            f"({shot.end - shot.start:.2f}s, {format_beats(beats_in(tl, index))} beats){trans}. {state}.")


def slot_notes(project: Project, slot: Slot | None) -> list[str]:
    """Whether the clip can fill its panel, and how the resolved slot plays it: beat sync (when the clip has marked beats), a speed ramp or a beat warp."""
    if slot is None:
        return []
    notes = []
    if slot.misfit:
        notes.append(f"✕ Invalid: {slot.misfit[0].lower()}{slot.misfit[1:]}. It would have to be zoomed in until "
                     "it looks grainy, so it won't render. Use a tall panel (a triptych column, a split half or "
                     "the narrow side of wide_left/right) or another clip.")
    if slot.clip is not None and slot.sync and slot.time_map is None:
        marked = next((c.beats for c in project.clips if str(project.resolve(c.path)) == str(slot.clip)), [])
        if marked:
            text = (f"{slot.beat_hits} marked beat{'s' if slot.beat_hits != 1 else ''} on the "
                    f"beat; plays from {slot.start:.2f}s")
            if abs(slot.rate - 1.0) > 1e-3:
                text += f" at {slot.rate * 100:.0f}% speed"
            notes.append(text)
    if slot.time_map is not None and slot.time_map.anchors:
        tm = slot.time_map
        speeds = [s.speed for s in tm.segments]
        n = len(tm.anchors)
        pace = (f"at {speeds[0] * 100:.0f}% speed" if len(speeds) == 1
                else f"at {min(speeds) * 100:.0f}% to {max(speeds) * 100:.0f}% speed")
        notes.append(f"Beat warp: {n} marked beat{'s' if n != 1 else ''} on the beat; plays from {tm.start:.2f}s {pace}")
    elif slot.time_map is not None:
        tm = slot.time_map
        text = f"Speed ramp: {tm.segments[0].speed:g}x, then {tm.segments[-1].speed:g}x"
        if tm.landing is not None:  # an effect that doesn't say where it lands just gets the speeds
            text += f" from {tm.landing:.2f}s into the shot (clip moment {tm.source_at(tm.landing):.2f}s)"
        notes.append(text)
    return notes

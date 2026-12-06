"""What the Timeline inspector says about a shot and its slots (app.shot_notes), without Qt."""

from pathlib import Path

import numpy as np

from ezmvm.app import clock, shot_summary, slot_notes
from ezmvm.choreography import Clip, Project, SectionSpec, ShotSpec
from ezmvm.footage import InMemoryCatalog
from ezmvm.plugins import default_registry
from ezmvm.plugins.base import Segment, TimeMap
from ezmvm.timeline import build_timeline
from ezmvm.timeline.model import Slot

BASE = Path("/footage").resolve()


def test_clock():
    assert [clock(t) for t in (0, 5, 65, 61.5, 600.25)] == ["0:00", "0:05", "1:05", "1:01.5", "10:00.2"]


def test_shot_summary_says_where_how_long_and_whether_pinned():
    p = Project(base_dir=BASE)
    p.transitions.pool = ["fade"]
    p.transitions.unit, p.transitions.duration = "seconds", 0.3
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0, shots=[ShotSpec(beats=2.5)])]
    tl = build_timeline(p, np.arange(0, 8, 0.5), 8.0, default_registry(), catalog=InMemoryCatalog({}))
    assert shot_summary(tl, 0) == "Verse: 0:00 to 0:01.2 (1.25s, 2½ beats), then fade (0.30s). pinned."
    assert shot_summary(tl, 1).endswith("generated (editing pins it).")


def test_slot_notes():
    p = Project(base_dir=BASE, clips=[Clip("marked.mp4", beats=[1.0, 2.0]), Clip("plain.mp4")])
    synced = Slot(BASE / "marked.mp4", 0.5, "A", "#fff", rate=1.05, beat_hits=1)
    assert slot_notes(p, synced) == ["1 marked beat on the beat; plays from 0.50s at 105% speed"]
    assert slot_notes(p, Slot(BASE / "marked.mp4", 0.0, "A", "#fff", beat_hits=2)) == [
        "2 marked beats on the beat; plays from 0.00s"]
    assert slot_notes(p, Slot(BASE / "marked.mp4", 0.0, "A", "#fff", sync=False)) == []
    assert slot_notes(p, Slot(BASE / "plain.mp4", 0.0, "A", "#fff")) == []  # nothing marked
    assert slot_notes(p, None) == []
    ramp = TimeMap((Segment(0.0, 3.0, 2.0), Segment(1.0, 5.0, 0.5)), landing=1.0)
    assert slot_notes(p, Slot(BASE / "marked.mp4", 3.0, "A", "#fff", time_map=ramp)) == [
        "Speed ramp: 2x, then 0.5x from 1.00s into the shot (clip moment 5.00s)"]
    unlanded = TimeMap(ramp.segments)
    assert slot_notes(p, Slot(BASE / "marked.mp4", 3.0, "A", "#fff", time_map=unlanded)) == ["Speed ramp: 2x, then 0.5x"]

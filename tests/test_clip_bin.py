"""The Timeline tab's clip bin, tested without Qt or video files (app.clip_bin with an InMemoryCatalog)."""

from pathlib import Path
from types import SimpleNamespace

from ezmvm.app import BinEntry, bin_entries, bin_rows, selection_clips
from ezmvm.choreography import Clip, Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.footage import ClipFacts, InMemoryCatalog

BASE = Path("/footage").resolve()


def _tl(*clips):
    """A stand-in timeline whose shots use `clips` (one slot each)."""
    return SimpleNamespace(shots=[SimpleNamespace(slots=[SimpleNamespace(clip=BASE / c)]) for c in clips])


def _project():
    p = Project(base_dir=BASE)
    p.clips = [Clip("wide.mp4", start=1.0, end=9.0, beats=[2.0, 3.0]), Clip("tall.mp4"), Clip("gone.mp4"),
               Clip("sound.wav")]
    p.sections = [SectionSpec("Verse", 0.0, shots=[ShotSpec(slots=[SlotSpec(clip="tall.mp4"),
                                                                   SlotSpec(clip="wide.mp4", follow="left")])])]
    return p


CATALOG = InMemoryCatalog({BASE / "wide.mp4": ClipFacts(6.0), BASE / "tall.mp4": ClipFacts(4.25, shape="vertical"),
                           BASE / "sound.wav": ClipFacts(30.0, has_video=False)})


def test_entries_describe_each_clip_in_project_order():
    wide, tall, gone, sound = bin_entries(_project(), _tl("wide.mp4", "wide.mp4", "tall.mp4"), CATALOG)
    assert wide == BinEntry(str(BASE / "wide.mp4"), "6.0s · horizontal · ♪2", used=2, usable=5.0, shape="horizontal")
    assert tall == BinEntry(str(BASE / "tall.mp4"), "4.2s · vertical", used=1, usable=4.25, shape="vertical", placed=1)
    assert gone == BinEntry(str(BASE / "gone.mp4"), "missing", readable=False)
    assert sound.info == "30.0s · ?" and sound.shape is None  # no picture: no shape
    assert wide.label == "wide.mp4\n6.0s · horizontal · ♪2 · used 2×"
    assert tall.placed_note == "\nPlaced in 1 slot"


def test_rows_put_placed_clips_first_and_too_short_ones_last():
    a = BinEntry("/a", "", usable=2.0, shape="horizontal")
    b = BinEntry("/b", "", usable=9.0, shape="vertical", placed=1)
    c = BinEntry("/c", "", usable=None, shape="horizontal")
    d = BinEntry("/d", "", usable=1.0, shape="horizontal", placed=2)
    assert [r.entry.path for r in bin_rows([d, c, b, a])] == ["/b", "/d", "/a", "/c"]  # alphabetical in groups
    rows = bin_rows([a, b, c, d], need=3.0)
    assert [(r.entry.path, r.too_short) for r in rows] == [("/b", False), ("/c", False), ("/d", True), ("/a", True)]
    assert rows[-1].tooltip(3.0) == "/a\nToo short: 2.0s usable, this needs 3.0s"
    assert [r.entry.path for r in bin_rows([a, b, c, d], shape="vertical")] == ["/b"]


def test_rows_are_alphabetical_by_file_name_ignoring_case_and_reading_numbers():
    names = ["/x/clip10.mp4", "/y/Clip2.mp4", "/a/zebra.mp4", "/z/apple.mp4", "/b/clip1.mp4"]
    rows = bin_rows([BinEntry(n, "") for n in names])
    assert [r.entry.path for r in rows] == ["/z/apple.mp4", "/b/clip1.mp4", "/y/Clip2.mp4", "/x/clip10.mp4",
                                            "/a/zebra.mp4"]


def test_selection_clips_come_first_even_when_too_short():
    a = BinEntry("/a", "", usable=9.0)
    b = BinEntry("/b", "", usable=9.0, placed=1)
    c = BinEntry("/c", "", usable=1.0)
    rows = bin_rows([a, b, c], need=3.0, selection={"/c"})
    assert [(r.entry.path, r.in_selection, r.too_short) for r in rows] == [
        ("/c", True, True), ("/b", False, False), ("/a", False, False)]
    assert "Used in the selection" in rows[0].tooltip(3.0) and "Too short" in rows[0].tooltip(3.0)


def test_selection_clips_of_a_shot_or_a_section():
    from ezmvm.timeline import Timeline, TimelineSection, TimelineShot
    from ezmvm.timeline.model import Slot
    import numpy as np

    def shot(section, *clips):
        return TimelineShot(0, 1, section, "single", [Slot(Path(c) if c else None, 0, "", "#000") for c in clips], None)
    secs = [TimelineSection("A", 0, 2, "#000", np.array([]), None), TimelineSection("B", 2, 4, "#000", np.array([]), None)]
    tl = Timeline(4, secs, [shot(0, "/a"), shot(0, "/b", None), shot(1, "/c", "/a")])
    assert selection_clips(tl, shot=1) == {"/b"}
    assert selection_clips(tl, section=0) == {"/a", "/b"}
    assert selection_clips(tl, section=1) == {"/c", "/a"}
    assert selection_clips(tl) == set() and selection_clips(None, shot=0) == set()
    assert selection_clips(tl, shot=9) == set()

"""The timeline reads footage facts (does a clip exist, how long, what shape) only through a FootageCatalog,
so it can be resolved and tested with no video files at all."""

from pathlib import Path

import numpy as np
import pytest

from ezmvm.config import Clip, Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.footage import ClipFacts, InMemoryCatalog, shape_of_size
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline

REG = default_registry()
BEATS = np.arange(0.0, 8.0, 0.5)


def project(tmp_path: Path, *clips: Clip) -> Project:
    p = Project(base_dir=tmp_path, clips=list(clips))
    p.transitions.pool = ["cut"]
    return p


def test_shape_of_size():
    assert shape_of_size(1920, 1080) == "horizontal"
    assert shape_of_size(1080, 1920) == "vertical"
    assert shape_of_size(500, 490) == "square"


def test_in_memory_catalog_answers_for_known_paths_only(tmp_path):
    cat = InMemoryCatalog({tmp_path / "a.mp4": ClipFacts(4.0, shape="vertical")})
    assert cat.exists(tmp_path / "a.mp4") and not cat.exists(tmp_path / "b.mp4")
    assert cat.facts(tmp_path / "a.mp4") == ClipFacts(4.0, True, "vertical")
    with pytest.raises(FileNotFoundError):
        cat.facts(tmp_path / "b.mp4")


def test_timeline_resolves_without_any_files_on_disk(tmp_path):
    p = project(tmp_path, Clip("wide.mp4"), Clip("tall.mp4"))
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, every=4, layout="triptych")]
    cat = InMemoryCatalog({tmp_path / "wide.mp4": ClipFacts(30.0, shape="horizontal"),
                           tmp_path / "tall.mp4": ClipFacts(30.0, shape="vertical")})
    tl = build_timeline(p, BEATS, 8.0, REG, catalog=cat)
    # Triptych columns are tall, so the vertical clip fills one; it can't fill two at once, so the wide clip
    # takes another (with two clips for three columns, one has to show twice).
    for sh in tl.shots:
        names = [sl.clip.name for sl in sh.slots]
        assert "tall.mp4" in names and "wide.mp4" in names


def test_clip_trims_and_missing_files_come_from_the_catalog(tmp_path):
    p = project(tmp_path, Clip("a.mp4", start=1.0), Clip("gone.mp4"))
    cat = InMemoryCatalog({tmp_path / "a.mp4": ClipFacts(3.0)})
    tl = build_timeline(p, BEATS, 8.0, REG, catalog=cat)
    picks = [sl for sh in tl.shots for sl in sh.slots]
    assert {sl.clip.name for sl in picks} == {"a.mp4"}  # the missing clip is skipped, as for animatics
    assert all(1.0 <= sl.start < 3.0 for sl in picks)


def test_clip_without_video_is_an_error(tmp_path):
    p = project(tmp_path, Clip("song.mp3"))
    cat = InMemoryCatalog({tmp_path / "song.mp3": ClipFacts(30.0, has_video=False)})
    with pytest.raises(ValueError, match="no video stream"):
        build_timeline(p, BEATS, 8.0, REG, catalog=cat)


def test_explicit_clip_missing_from_the_catalog(tmp_path):
    p = project(tmp_path)
    p.sections = [SectionSpec("A", 0.0, shots=[ShotSpec(slots=[SlotSpec(clip="x.mp4", label="X")])])]
    with pytest.raises(FileNotFoundError):
        build_timeline(p, BEATS, 8.0, REG, catalog=InMemoryCatalog({}))
    tl = build_timeline(p, BEATS, 8.0, REG, footage=False, catalog=InMemoryCatalog({}))
    assert tl.shots[0].slots[0].clip is None and tl.shots[0].slots[0].label == "X"


def test_beat_sync_reads_clip_length_from_the_catalog(tmp_path):
    """An untrimmed clip's usable end is its length; sync must not reach past it."""
    p = project(tmp_path, Clip("hit.mp4", beats=[0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]))
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0,
                              shots=[ShotSpec(beats=4, slots=[SlotSpec(clip="hit.mp4", start=1.6)])])]
    cat = InMemoryCatalog({tmp_path / "hit.mp4": ClipFacts(4.0)})
    tl = build_timeline(p, BEATS, 8.0, REG, catalog=cat)
    slot = tl.shots[0].slots[0]
    assert slot.beat_hits > 0
    assert slot.start + slot.rate * tl.shots[0].length <= 4.0 + 1e-6

"""The application layer: clip-bin imports and the project document, tested without Qt."""

from pathlib import Path

from ezmvm.app import ProjectDocument, clip_index, clips_to_remove, plan_clip_import
from ezmvm.choreography import Clip, Project
from ezmvm.storage import load_project

VIDEO = {".mp4", ".mkv"}


def touch(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return str(path)


# ------------------------------------------------------------------ clip bin
def test_import_skips_clips_already_in_the_bin_and_reports_what_it_did(tmp_path):
    a = touch(tmp_path / "a.mp4")
    touch(tmp_path / "f" / "b.mp4")
    touch(tmp_path / "f" / "notes.txt")  # inside a dropped folder: ignored quietly
    pdf = touch(tmp_path / "doc.pdf")
    result = plan_clip_import([a, str(tmp_path / "f"), pdf, a], VIDEO, [Clip(path="a.mp4")], tmp_path)
    assert result.new == [str(tmp_path / "f" / "b.mp4")]
    assert result.duplicates == 2 and result.skipped == [pdf]
    assert result.message() == "Added 1 clip. 2 already in the list. Skipped 1 non-video file: doc.pdf"


def test_import_of_nothing_useful_says_so(tmp_path):
    assert plan_clip_import([], VIDEO, [], tmp_path).message() == "No video files found in what was dropped."


def test_find_and_remove_clips_by_absolute_path(tmp_path):
    clips = [Clip(path="a.mp4"), Clip(path=str(tmp_path / "b.mp4")), Clip(path="a.mp4")]
    assert clip_index(clips, str(tmp_path / "b.mp4"), tmp_path) == 1
    assert clip_index(clips, str(tmp_path / "zzz.mp4"), tmp_path) is None
    assert clips_to_remove(clips, [str(tmp_path / "a.mp4")], tmp_path) == [2, 0]  # last first


# ------------------------------------------------------------------ document
def test_document_tracks_file_and_unsaved_changes(tmp_path):
    doc = ProjectDocument()
    p = Project(base_dir=tmp_path)
    assert doc.title.startswith("Untitled[*]")
    doc.mark_clean(p)
    assert doc.is_modified(p) is False
    p.beats.every = 8
    assert doc.is_modified(p) is True
    assert doc.is_modified(None) is None  # half-edited: no verdict

    path = tmp_path / "mine.toml"
    doc.save(p, path)
    assert doc.path == path and doc.title.startswith("mine.toml[*]") and doc.is_modified(p) is False
    assert load_project(path).beats.every == 8


def test_failed_open_keeps_the_old_file(tmp_path):
    doc = ProjectDocument()
    good = tmp_path / "good.toml"
    doc.save(Project(base_dir=tmp_path), good)
    try:
        doc.open(tmp_path / "missing.toml")
    except Exception:
        pass
    assert doc.path == good

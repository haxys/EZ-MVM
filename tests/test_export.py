"""Timeline export: the edit list (tracks, merges, dissolves, markers) and the OpenTimelineIO file."""

from pathlib import Path

import numpy as np
import pytest

from ezmvm.choreography import Clip, IntroSettings, OverlaySpec, Project, SectionSpec
from ezmvm.export import IntroMedia, SongMedia, edit_list
from ezmvm.timeline import Slot, Timeline, TimelineSection, TimelineShot

otio = pytest.importorskip("opentimelineio")

A, B, C = Path("/footage/a.mp4"), Path("/footage/b.mp4"), Path("/footage/c.mp4")


def _project(**kw) -> Project:
    p = Project(**kw)
    p.output.fps = 10  # 1 frame = 0.1 s keeps the arithmetic readable
    p.audio.fade_out = 0
    return p


def _timeline(shots, duration=None) -> Timeline:
    duration = duration or shots[-1].end
    return Timeline(duration, [TimelineSection("Verse", 0.0, duration, "#2f9e6a", np.array([]), None)], shots)


def _shot(start, end, slots, layout="single", transition=None, td=0.0, section=0):
    return TimelineShot(start, end, section, layout, slots, transition, td)


def _slot(clip, start=0.0, **kw):
    return Slot(clip, start, "", "#3b6fd8", **kw)


def test_single_shots_with_a_fade_are_one_track_and_a_dissolve():
    tl = _timeline([_shot(0, 2, [_slot(A, 1.0)], transition="fade", td=0.5),
                    _shot(2, 4, [_slot(B, 3.0, rate=1.05)])])
    edit = edit_list(_project(), tl, SongMedia(Path("/song.wav"), 12.0))
    assert len(edit.video) == 1 and edit.frames == 40
    a, b = edit.video[0].cuts
    assert (a.start, a.frames, a.in_frame, a.dissolve) == (0, 20, 10, 0)
    assert (b.start, b.frames, b.in_frame, b.dissolve, b.rate) == (20, 20, 30, 5, 1.05)
    song = edit.audio[0].cuts[0]
    assert (song.start, song.frames, song.in_frame) == (0, 40, 120)
    assert [m.name for m in edit.markers] == ["Verse"]
    assert edit.dropped == []


def test_continued_clip_stays_on_its_track_and_merges():
    # single A -> triptych whose centre continues A from the same frame -> single B
    tl = _timeline([
        _shot(0, 1, [_slot(A, 0.0)], transition="cut"),
        _shot(1, 2, [_slot(B, name="left"), _slot(A, 1.0, follows=0, name="centre"), _slot(C, name="right")],
              layout="triptych", transition="wipeleft", td=0.3),
        _shot(2, 3, [_slot(B, 5.0)]),
    ])
    edit = edit_list(_project(), tl)
    v1, v2, v3 = edit.video
    assert [(c.source, c.start, c.frames) for c in v1.cuts] == [(A, 0, 20), (B, 20, 10)]
    assert v1.cuts[1].dissolve == 3  # wipe exported as a dissolve
    assert [(c.source, c.start) for c in v2.cuts] == [(B, 10)]
    assert [(c.source, c.start) for c in v3.cuts] == [(C, 10)]
    shot_marker = next(m for m in edit.markers if m.kind == "shot")
    assert shot_marker.frame == 10
    assert shot_marker.name == "triptych: left = b.mp4 on V2, centre = a.mp4 on V1, right = c.mp4 on V3"
    assert any("multi-panel" in n for n in edit.dropped)
    assert any("wipeleft ×1" in n for n in edit.dropped)


def test_continued_clip_from_another_frame_is_a_new_cut_without_dissolve():
    tl = _timeline([_shot(0, 1, [_slot(A, 0.0)], transition="fade", td=0.2),
                    _shot(1, 2, [_slot(A, 3.0, follows=0)])])
    cuts = edit_list(_project(), tl).video[0].cuts
    assert [(c.in_frame, c.dissolve) for c in cuts] == [(0, 0), (30, 0)]


def test_placeholders_clip_sound_intro_and_what_is_dropped():
    p = _project(overlays=[OverlaySpec("watermark", {"path": "logo.png"})])
    p.audio.fade_out = 2.0
    tl = _timeline([_shot(0, 1, [Slot(None, 0.0, "hero", "#d8553b")]),
                    _shot(1, 2, [_slot(A, 2.0, audio=True)])])
    edit = edit_list(p, tl, SongMedia(Path("/song.wav"), 0.0), IntroMedia(Path("/logo.svg"), 3.0, still=True))
    v1 = edit.video[0].cuts
    assert (v1[0].still, v1[0].frames) == (True, 30)
    assert (v1[1].source, v1[1].name, v1[1].color, v1[1].start) == (None, "hero", "#d8553b", 30)
    assert [(t.name, t.cuts[0].start) for t in edit.audio] == [("Song", 30), ("Clip sound (V1)", 40)]
    assert edit.audio[1].cuts[0].in_frame == 20
    assert edit.markers[0].frame == 30  # sections move with the intro
    text = " ".join(edit.dropped)
    assert "watermark" in text and "fade-out" in text and "logo opener" in text


def _write(tmp_path, tl, project=None, **kw):
    from ezmvm.builtin.exporters import OtioExporter

    edit = edit_list(project or _project(), tl, SongMedia(Path("/song.wav"), 0.0), **kw)
    path = tmp_path / "cut.otio"
    notes = OtioExporter().write(edit, path)
    return otio.adapters.read_from_file(str(path)), notes


def test_otio_file_reads_back_with_the_right_ranges(tmp_path):
    tl = _timeline([_shot(0, 2, [_slot(A, 1.0)], transition="fade", td=0.5),
                    _shot(2, 3, [Slot(None, 0.0, "hero", "#d8553b")]),
                    _shot(3, 4, [_slot(B, 0.5, rate=0.95)], section=0)])
    tl.sections.append(TimelineSection("Chorus", 3.0, 4.0, "#d8553b", np.array([]), None))
    read, notes = _write(tmp_path, tl)
    v1, song = read.tracks
    assert v1.kind == otio.schema.TrackKind.Video and song.kind == otio.schema.TrackKind.Audio
    clip_a, fade, hero, clip_b = v1
    assert clip_a.media_reference.target_url == "/footage/a.mp4"  # a path: Kdenlive doesn't read file:// URLs
    assert clip_a.source_range.start_time.value == 10 and clip_a.source_range.duration.value == 20
    assert isinstance(fade, otio.schema.Transition)
    assert (fade.in_offset.value, fade.out_offset.value) == (0, 5)  # fades in from the cut, as rendered
    assert hero.media_reference.generator_kind == "kdenlive:SolidColor"
    assert hero.media_reference.parameters["kdenlive"]["color"] == "0xd8553bff"
    assert clip_b.effects[0].time_scalar == pytest.approx(0.95)
    assert v1.range_of_child_at_index(3).start_time.value == 30
    assert song[0].source_range.duration.value == 40
    assert [(m.name, m.marked_range.start_time.value, m.color) for m in read.tracks.markers] == \
        [("Verse", 0, "GREEN"), ("Chorus", 30, "RED")]
    assert read.duration().rate == 10
    assert any("normal speed" in n for n in notes)


def test_otio_gaps_on_upper_tracks(tmp_path):
    tl = _timeline([_shot(0, 1, [_slot(A)]),
                    _shot(1, 2, [_slot(A, 1.0), _slot(B)], layout="split"),
                    _shot(2, 3, [_slot(C)])])
    read, _ = _write(tmp_path, tl)
    v2 = read.tracks[1]
    assert isinstance(v2[0], otio.schema.Gap) and v2[0].source_range.duration.value == 10
    assert v2[1].media_reference.target_url == "/footage/b.mp4"


def test_export_project_end_to_end(media, tmp_path):
    from ezmvm.app import export_project

    p = Project(base_dir=media, clips=[Clip("a.mp4"), Clip("b.mp4")])
    p.audio.path = "song.wav"
    p.output.path = str(tmp_path / "video.mp4")
    p.output.fps = 25
    p.transitions.pool = ["fade"]
    p.intro = IntroSettings("logo.png", duration=2.0)
    p.sections = [SectionSpec("Intro", 0.0), SectionSpec("Drop", 4.0, layout="split")]
    result = export_project(p, tmp_path / "video")
    assert result.path == tmp_path / "video.otio" and result.format == "otio"
    read = otio.adapters.read_from_file(str(result.path))
    v1 = read.tracks[0]
    assert v1[0].media_reference.target_url.endswith("logo.png")
    assert abs(read.duration().to_seconds() - 10.0) < 0.1  # 2 s logo + 8 s song
    assert [m.name for m in read.tracks.markers if m.color != "YELLOW"] == ["Intro", "Drop"]
    assert "Exported" in result.message()


def test_cli_export(media, tmp_path, capsys):
    from ezmvm.cli import main
    from ezmvm.storage import save_project

    p = Project(base_dir=media, clips=[Clip(str(media / "a.mp4"))])
    p.audio.path = str(media / "song.wav")
    proj = tmp_path / "p.toml"
    save_project(p, proj)
    out = tmp_path / "cut.otio"
    assert main(["export", str(proj), "-o", str(out)]) == 0
    assert out.exists() and "Exported" in capsys.readouterr().out
    assert main(["export", "--list"]) == 0
    assert "otio" in capsys.readouterr().out


def test_main_panel_goes_on_top():
    from ezmvm.plugins import default_registry

    tl = _timeline([_shot(0, 1, [_slot(A, name="wide"), _slot(B, name="tall")], layout="wide_left"),
                    _shot(1, 2, [_slot(A), _slot(B), _slot(C)], layout="triptych")])
    edit = edit_list(_project(), tl, registry=default_registry())
    top = {m.frame: m.name for m in edit.markers if m.kind == "shot"}
    assert "wide = a.mp4 on V2, tall = b.mp4 on V1" in top[0]
    assert "slot 2 = b.mp4 on V3" in top[10]  # the centre column

"""Offscreen smoke tests for the GUI (skipped when PySide6 or Qt's system libraries are missing)."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from ezmvm.config import Project, SectionSpec  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, media, tmp_path):
    from ezmvm.gui.app import MainWindow

    p = Project(base_dir=media)
    p.audio.path = str(media / "song.wav")
    p.beats.min_shot = 0.25
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, first_beat=0.0)]
    p.save(tmp_path / "p.toml")
    w = MainWindow()
    w.open_project(str(tmp_path / "p.toml"))
    w.tabs.setCurrentWidget(w.timeline)
    yield w
    w.close()


def test_timeline_editing_round_trip(window, tmp_path):
    ed = window.timeline
    assert ed.tl is not None and len(ed.tl.shots) > 2
    ed.add_section(4.0)
    assert [s.start for s in window._loaded.sections] == [0.0, 4.0]

    ed.select_shot(1)
    ed.inspector.h_layout.setCurrentText("triptych_mirror")
    assert ed.tl.shots[1].layout == "triptych_mirror" and ed.tl.shots[1].spec_index == 1

    ed.select_section(1)
    ed.inspector.s_every.setValue(2)
    assert window._loaded.sections[1].every == 2
    ed.undo()
    assert window._loaded.sections[1].every is None

    # Tap tempo at 100 BPM into the second section.
    for i in range(6):
        ed.canvas.playhead = 4.2 + 0.6 * i
        ed.tap()
    assert abs(window._loaded.sections[1].bpm - 100) < 1

    out = tmp_path / "saved.toml"
    window.project_from_widgets().save(out)
    back = Project.load(out)
    assert back.sections[0].shots[1].layout == "triptych_mirror"
    assert abs(back.sections[1].bpm - 100) < 1


def test_boundary_drag_and_delete(window):
    ed = window.timeline
    ed.add_section(4.0)
    ed._drag_boundary(1, 5.0, False)
    ed._drag_boundary(1, 5.5, True)
    assert window._loaded.sections[1].start == 5.5
    ed.undo()  # the whole drag is one undo step
    assert window._loaded.sections[1].start == 4.0
    ed.remove_section(1)
    assert len(window._loaded.sections) == 1


def test_drop_clips_on_slots(window, media):
    ed = window.timeline
    ed.select_shot(0)
    ed.inspector.h_layout.setCurrentText("triptych")
    ed.assign_clips(0, 2, [str(media / "tall.mp4")])
    assert ed.tl.shots[0].slots[2].clip.name == "tall.mp4"
    assert any(c.path.endswith("tall.mp4") for c in window.project_from_widgets().clips)  # added to the bin
    assert ed.bin.count() == 1
    # The canvas maps a point in the right third of the shot to slot 2.
    from ezmvm.gui.timeline_editor import LANE_Y
    shot = ed.tl.shots[0]
    x = ed.canvas.x(shot.start + 0.9 * (shot.end - shot.start))
    assert ed.canvas.slot_at(x, LANE_Y["shots"] + 20) == (0, 2)


def test_scene_split_dialog_adds_clips(window, media, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.mp4").write_bytes((media / "a.mp4").read_bytes())
    before = window.clip_list.count()
    dlg = window.open_scene_split()
    dlg.src.edit.setText(str(src))
    dlg.dst.edit.setText(str(tmp_path / "clips"))
    dlg.start()
    assert dlg.wait()
    QtWidgets.QApplication.processEvents()
    assert [r.source.name for r in dlg.results] == ["a.mp4"]
    assert window.clip_list.count() == before + len(dlg.results[0].clips) >= before + 1
    dlg.close()


def test_mark_clip_beats_dialog(window, media, tmp_path):
    window.add_clip_paths([str(media / "bounce.mp4"), str(media / "a.mp4")])
    dlg = window.open_clip_beats(0)
    assert dlg.path.endswith("bounce.mp4")
    dlg.snap.setChecked(False)
    dlg.strip.playhead = 1.2
    assert dlg.mark() == 1.2
    dlg.nudge(1)  # one frame later at 30 fps
    assert dlg.strip.beats == [pytest.approx(1.233, abs=1e-3)]
    dlg.delete_selected()
    assert dlg.strip.beats == []
    dlg.suggest(wait=True)
    assert len(dlg.strip.beats) >= 6
    dlg.snap.setChecked(True)
    dlg.clear()
    assert dlg.mark(0.62) == pytest.approx(0.5, abs=0.04)  # a late tap snaps back onto the impact
    dlg.show_clip(1)  # beats are kept per clip while moving between clips
    dlg.snap.setChecked(False)
    dlg.mark(2.0)
    dlg.accept()
    clips = window.project_from_widgets().clips
    assert len(clips[-2].beats) == 1 and clips[-1].beats == [2.0]
    assert "♪ 1 beat" in window.clip_list.item(window.clip_list.count() - 1).text()

    window.sync_box.setChecked(False)
    out = tmp_path / "beats.toml"
    window.project_from_widgets().save(out)
    back = Project.load(out)
    assert back.clips[-1].beats == [2.0] and back.clip_sync.enabled is False


def test_clip_sound_toggle_and_preview(window, media, tmp_path):
    ed = window.timeline
    ed.assign_clips(0, 0, [str(media / "talk.mp4")])
    ed.select_shot(0)

    def widgets():
        boxes = [b for b in ed.inspector.findChildren(QtWidgets.QCheckBox)
                 if b.text().startswith("Play the clip's own sound")]
        return boxes[-1], [s for s in ed.inspector.findChildren(QtWidgets.QSpinBox) if s.suffix() == " %"][-1]

    assert ed._playback_source()[0].endswith("song.wav")  # nothing asks for clip sound yet
    sound, vol = widgets()
    assert not sound.isChecked() and not vol.isEnabled()
    sound.setChecked(True)
    slot = window._loaded.sections[0].shots[0].slots[0]
    assert slot.audio is True and ed.tl.shots[0].slots[0].audio
    _, vol = widgets()
    vol.setValue(50)
    assert window._loaded.sections[0].shots[0].slots[0].volume == 0.5

    window.duck.setValue(40)
    assert window.project_from_widgets().audio.duck == pytest.approx(0.4)
    path, offset = ed._playback_source()
    assert path.endswith(".wav") and "preview_" in path and offset == 0.0
    assert ed._playback_source()[0] == path  # cached until something changes

    # A clip without sound says so.
    ed.assign_clips(1, 0, [str(media / "a.mp4")])
    ed.select_shot(1)
    labels = [lb.text() for lb in ed.inspector.findChildren(QtWidgets.QLabel)]
    assert "This clip has no sound." in labels


def test_slot_can_continue_the_previous_shot(window, media):
    from PySide6.QtWidgets import QComboBox

    ed = window.timeline
    ed.select_shot(0)
    ed.inspector.h_layout.setCurrentText("split")
    ed.assign_clips(0, 0, [str(media / "a.mp4")])
    ed.select_shot(1)
    ed.inspector.h_layout.setCurrentText("triptych")
    follow = next(c for c in ed.inspector.findChildren(QComboBox) if c.findData("left") >= 0)
    follow.setCurrentIndex(follow.findData("left"))
    shot0, shot1 = ed.tl.shots[0], ed.tl.shots[1]
    assert shot1.slots[0].clip.name == "a.mp4" and shot1.slots[0].follows == 0
    assert abs(shot1.slots[0].start - (shot0.slots[0].start + shot0.end - shot0.start)) < 1e-6
    assert window.project_from_widgets().sections[0].shots[1].slots[0].follow == "left"


def test_shot_and_section_effects(window, media, tmp_path):
    ed = window.timeline
    ed.assign_clips(0, 0, [str(media / "bounce.mp4")])
    ed.select_shot(0)
    fx = ed.inspector.h_effects
    assert set(fx.boxes) >= {"speed_ramp", "pulse"} and not fx.specs()
    fx.boxes["speed_ramp"].setChecked(True)
    shot = window._loaded.sections[0].shots[0]
    assert [e.type for e in shot.effects] == ["speed_ramp"] and shot.effects[0].options == {}
    assert ed.tl.shots[0].slots[0].time_map is not None

    fx = ed.inspector.h_effects  # the page is rebuilt after each edit
    _, smooth = fx.controls["speed_ramp"]["smooth"]
    smooth.setCurrentIndex(smooth.findData("motion"))
    assert window._loaded.sections[0].shots[0].effects[0].options == {"smooth": "motion"}
    assert "slower" in ed.inspector.h_effects.warning.text()

    # Section effects apply to every shot that doesn't set its own.
    ed.select_section(0)
    ed.inspector.s_effects.boxes["pulse"].setChecked(True)
    assert [e.type for e in window._loaded.sections[0].effects] == ["pulse"]
    assert [e.type for e in ed.tl.shots[0].effects] == ["speed_ramp"]
    assert [e.type for e in ed.tl.shots[1].effects] == ["pulse"]
    ed.select_shot(0)
    ed.inspector.h_fx_reset.click()
    assert window._loaded.sections[0].shots[0].effects is None
    assert [e.type for e in ed.tl.shots[0].effects] == ["pulse"]

    out = tmp_path / "fx.toml"
    window.project_from_widgets().save(out)
    assert Project.load(out).sections[0].effects[0].type == "pulse"


def test_section_pattern_setting(window):
    ed = window.timeline
    ed.select_section(0)
    ed.inspector.s_layout.setCurrentText("triptych")
    ed.inspector.s_every.setValue(1)
    ed.inspector.s_pattern.setCurrentIndex(ed.inspector.s_pattern.findData("alternate"))
    assert window._loaded.sections[0].pattern == "alternate"
    assert [s.follows for s in ed.tl.shots[1].slots] == [None, 1, 2]
    ed.inspector.s_pattern.setCurrentIndex(0)
    assert window._loaded.sections[0].pattern is None

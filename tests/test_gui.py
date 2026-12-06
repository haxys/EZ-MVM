"""Offscreen smoke tests for the GUI (skipped when PySide6 or Qt's system libraries are missing)."""

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from ezmvm.storage import load_project, save_project  # noqa: E402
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
    save_project(p, tmp_path / "p.toml")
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
    save_project(window.project_from_widgets(), out)
    back = load_project(out)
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
    x = ed.canvas.x_at(shot.start + 0.9 * (shot.end - shot.start))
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


def test_scene_split_dialog_defaults_and_shortest_scene(window):
    dlg = window.open_scene_split()
    assert dlg.sensitivity.value() == 2.0 and dlg.sensitivity.singleStep() == 0.5
    assert (dlg.sensitivity.minimum(), dlg.sensitivity.maximum()) == (0.5, 10.0)
    dlg.sensitivity.setValue(3.0)
    dlg.min_length.setValue(1.5)
    opts = dlg.options()
    assert opts.detector_options == {"sensitivity": 3.0}
    assert opts.min_length == 1.5 and "min_length" not in opts.detector_options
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

    window.media.sync_box.setChecked(False)
    out = tmp_path / "beats.toml"
    save_project(window.project_from_widgets(), out)
    back = load_project(out)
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

    window.output.duck.setValue(40)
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
    assert set(fx.boxes) >= {"speed_ramp", "beat_warp", "pulse"} and not fx.specs()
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
    save_project(window.project_from_widgets(), out)
    assert load_project(out).sections[0].effects[0].type == "pulse"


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


def _menu_actions(ed, _monkeypatch, lane, t):
    """The context menu's actions for a right-click at time t, without showing it."""
    return {a.text(): a for a in ed.context_menu(lane, t).actions() if a.text()}


def test_split_shot_from_context_menu(window, monkeypatch):
    ed = window.timeline
    window._loaded.sections[0].every = 8  # 4 s shots, bar starts at 0, 2, 4, 6
    ed.refresh()
    acts = _menu_actions(ed, monkeypatch, "shots", 1.4)
    assert "Split shot at downbeat 0:02" in acts
    acts["Split shot at downbeat 0:02"].trigger()
    assert [(s.start, s.end) for s in ed.tl.shots[:2]] == [(0.0, 2.0), (2.0, 4.0)]
    assert ed.canvas.selected_shot == 1
    ed.undo()
    assert ed.tl.shots[0].end == 4.0
    # One-bar shots: no downbeat inside, so the nearest beat, and the status line says so.
    window._loaded.sections[0].every = 4
    ed.refresh()
    ed.split_shot(1, 2.6)
    assert ed.tl.shots[1].end == 2.5 and "nearest beat" in ed.status.text()


def test_remove_clip_from_slot(window, media, monkeypatch):
    ed = window.timeline
    ed.select_shot(0)
    ed.inspector.h_layout.setCurrentText("triptych")
    ed.assign_clips(0, 0, [str(media / "tall.mp4"), str(media / "a.mp4")])
    shot = ed.tl.shots[0]
    ed.canvas.context_slot = (0, 1)  # right-clicked the centre panel: its clip comes first
    acts = _menu_actions(ed, monkeypatch, "shots", shot.start + 0.1)
    texts = [t for t in acts if t.startswith("Remove") and not t.startswith("Remove shot")]
    assert texts == ["Remove a.mp4 from 'center'", "Remove tall.mp4 from 'left'", "Remove all clips from this shot"]
    acts["Remove a.mp4 from 'center'"].trigger()
    assert ed.tl.shots[0].slots[1].clip is None and ed.tl.shots[0].slots[0].clip.name == "tall.mp4"
    ed.clear_slot(0, None)
    assert all(s.clip is None for s in ed.tl.shots[0].slots)
    assert "Remove clip (none assigned)" in _menu_actions(ed, monkeypatch, "shots", 0.1)


def test_clip_bin_fit_and_shape_filter(window, media):
    ed = window.timeline
    # b.mp4 is 3 s and square, a.mp4 5 s and horizontal, tall.mp4 5 s and vertical.
    window.add_clip_paths([str(media / "b.mp4"), str(media / "a.mp4"), str(media / "tall.mp4")])
    window._loaded.sections[0].every = 8  # 4 s shots (+ transition): b.mp4 is too short
    ed.refresh()

    def names():
        return [ed.bin.item(i).data(0x0100).rsplit("/", 1)[-1] for i in range(ed.bin.count())]

    def dimmed():
        return [ed.bin.item(i).data(0x0101) is True for i in range(ed.bin.count())]

    assert names() == ["a.mp4", "b.mp4", "tall.mp4"] and not any(dimmed())  # nothing selected: alphabetical
    ed.select_shot(0)  # a full-frame shot: b.mp4 is too short and tall.mp4 can't fill it, both grayed out
    assert names() == ["a.mp4", "b.mp4", "tall.mp4"] and dimmed() == [False, True, True]
    assert "can't fill a horizontal panel" in ed.bin.item(2).toolTip()
    for value, expect in (("vertical", ["tall.mp4"]), ("square", ["b.mp4"]), ("horizontal", ["a.mp4"])):
        ed.shape_filter.setCurrentIndex(ed.shape_filter.findData(value))
        assert names() == expect
    ed.shape_filter.setCurrentIndex(0)
    ed.select_section(0)
    assert names() == ["a.mp4", "b.mp4", "tall.mp4"]


def test_vertical_clip_in_a_wide_panel_is_invalid(window, media):
    """Kristen's rule: a vertical clip dropped on a full-frame panel is marked invalid (red, in the inspector
    too); a triptych column takes it, and with a column selected the bin no longer grays it out."""
    from ezmvm import edit
    ed = window.timeline
    window.add_clip_paths([str(media / "a.mp4"), str(media / "tall.mp4")])
    window._loaded.sections[0].every = 8
    ed.refresh()
    assert ed._drop_misfits(0, 0, [str(media / "tall.mp4")]) == [str(media / "tall.mp4")]
    assert ed._drop_misfits(0, 0, [str(media / "a.mp4")]) == []
    ed.assign_clips(0, 0, [str(media / "tall.mp4")])
    assert ed.tl.shots[0].slots[0].misfit == "Vertical clip in a horizontal panel"
    assert "can't fill this panel" in ed.status.text()
    assert ed.inspector.findChild(QtWidgets.QLabel, "slot0.invalid") is not None
    ed.canvas.grab()  # paints the invalid panel without errors

    def to_triptych(p, tl):
        sec_i, shot_i = edit.pin_shot(p, tl, 0)
        p.sections[sec_i].shots[shot_i].layout = "triptych"
    assert ed.apply(to_triptych)
    assert ed.tl.shots[0].slots[0].misfit is None
    ed.select_shot(0, 1)
    tall = next(i for i in range(ed.bin.count()) if ed.bin.item(i).data(0x0100).endswith("tall.mp4"))
    assert ed.bin.item(tall).data(0x0101) is not True


def test_clip_bin_lists_placed_clips_first(window, media):
    from ezmvm import edit
    ed = window.timeline
    window.add_clip_paths([str(media / "b.mp4"), str(media / "a.mp4"), str(media / "tall.mp4")])
    window._loaded.sections[0].every = 8  # 4 s shots: b.mp4 (3 s) is too short
    ed.refresh()

    def names():
        return [ed.bin.item(i).data(0x0100).rsplit("/", 1)[-1] for i in range(ed.bin.count())]

    def bold():
        return [ed.bin.item(i).font().bold() for i in range(ed.bin.count())]

    assert names() == ["a.mp4", "b.mp4", "tall.mp4"] and not any(bold())
    assert ed.apply(lambda p, tl: edit.assign_clips(p, tl, 1, 0, [str(media / "tall.mp4")]))
    assert names() == ["tall.mp4", "a.mp4", "b.mp4"] and bold() == [True, False, False]  # updates live
    assert "Placed in 1 slot" in ed.bin.item(0).toolTip()
    assert ed.apply(lambda p, tl: edit.assign_clips(p, tl, 0, 0, [str(media / "b.mp4")]))
    assert names() == ["b.mp4", "tall.mp4", "a.mp4"]  # placed clips are alphabetical
    ed.select_shot(1)  # 4 s needed: the too-short b.mp4 drops below every clip that fits, placed or not
    assert names()[0] == "tall.mp4" and names()[-1] == "b.mp4"  # shot 1's own clip is on top
    ed.undo()  # removing a placement moves the clip back down
    ed.select_section(0)
    assert names()[0] == "tall.mp4"


def test_clip_bin_top_decks_the_selection_and_timeline_marks_bin_clips(window, media):
    from ezmvm import edit
    ed = window.timeline
    window.add_clip_paths([str(media / "tall.mp4"), str(media / "b.mp4"), str(media / "a.mp4")])
    ed.refresh()

    def names():
        return [ed.bin.item(i).data(0x0100).rsplit("/", 1)[-1] for i in range(ed.bin.count())]

    def tinted():
        return [ed.bin.item(i).data(0x0103) is True for i in range(ed.bin.count())]

    assert ed.apply(lambda p, tl: edit.assign_clips(p, tl, 0, 0, [str(media / "tall.mp4")]))
    assert ed.apply(lambda p, tl: edit.assign_clips(p, tl, 1, 0, [str(media / "b.mp4")]))
    ed.select_shot(1)
    assert names()[0] == "b.mp4" and tinted()[0] and not any(tinted()[1:])
    ed.select_section(0)
    in_section = {sl.clip.name for s in ed.tl.shots if s.section == 0 for sl in s.slots if sl.clip}
    assert set(names()[:len(in_section)]) == in_section and sum(tinted()) == len(in_section)
    # The other way: selecting a clip in the bin marks the shots that show it.
    ed.bin.clearSelection()
    assert ed.canvas.marked_clips == set()
    item = next(ed.bin.item(i) for i in range(ed.bin.count()) if names()[i] == "b.mp4")
    item.setSelected(True)
    assert ed.canvas.marked_clips == {str(media / "b.mp4")}
    assert ed.canvas.uses_marked_clip(ed.tl.shots[1]) and not ed.canvas.uses_marked_clip(ed.tl.shots[0])
    ed.select_shot(0)  # repopulating keeps the bin selection and the marks
    assert ed.canvas.marked_clips == {str(media / "b.mp4")}
    ed.canvas.grab()  # paints without error


def test_switching_back_to_an_unchanged_timeline_reuses_it(window, media, monkeypatch):
    import ezmvm.gui.timeline_editor as te
    ed = window.timeline
    builds = []
    real = te.build_timeline
    monkeypatch.setattr(te, "build_timeline", lambda *a, **k: builds.append(1) or real(*a, **k))
    tl = ed.tl
    window.tabs.setCurrentIndex(0)
    window.tabs.setCurrentWidget(ed)
    assert ed.tl is tl and builds == []  # nothing changed: no rebuild
    window.add_clip_paths([str(media / "a.mp4")])  # a change on the other tab
    window.tabs.setCurrentIndex(0)
    window.tabs.setCurrentWidget(ed)
    assert ed.tl is not tl and len(builds) == 1 and ed.bin.count() == 1
    ed.split_shot(1, 2.6)  # edits always rebuild
    assert len(builds) == 2
    window.analyse()  # "Re-detect beats"
    assert len(builds) == 3


def test_remove_shot_from_context_menu(window):
    ed = window.timeline
    acts = {a.text(): a for a in ed.context_menu("shots", 2.5).actions() if a.text()}
    acts["Remove shot (the previous one takes its time)"].trigger()
    assert (ed.tl.shots[0].start, ed.tl.shots[0].end) == (0.0, 4.0) and ed.canvas.selected_shot == 0
    ed.undo()
    assert ed.tl.shots[0].end == 2.0
    assert "Remove shot (the next one takes its time)" in {a.text() for a in ed.context_menu("shots", 0.5).actions()}
    ed.select_shot(1)
    ed.remove_shot()  # the Delete key
    assert ed.tl.shots[0].end == 4.0


def test_credits_settings_round_trip(window, tmp_path):
    from ezmvm.config import CreditsSettings

    window.extras.credits_box.setChecked(True)
    window.extras.credits_text.setPlainText("\n".join(f"Name {i}" for i in range(30)))
    window._select(window.extras.credits_place, "overlap")
    window.extras.credits_dim.setValue(40)
    window.extras.credits_dur.setValue(0)
    assert "Each line is on screen" in window.extras.credits_hint.text()
    assert not window.extras.credits_bg.isEnabled()
    window.extras.credits_dur.setValue(3)
    assert "too fast" in window.extras.credits_hint.text()

    p = window.project_from_widgets()
    assert p.credits.placement == "overlap" and p.credits.dim == 0.4 and p.credits.scroll
    save_project(p, tmp_path / "c.toml")
    window.open_project(str(tmp_path / "c.toml"))
    assert window.extras.credits_place.currentData() == "overlap" and window.extras.credits_dim.value() == 40

    window._select(window.extras.credits_place, "append")
    window.extras.credits_bg.setText("bg.png")
    assert window.project_from_widgets().credits.background == "bg.png"
    window.extras.credits_bg.setText("")
    window.extras._credits_extra = CreditsSettings(background="bg.png")
    assert window.project_from_widgets().credits.background == "black"


def test_beat_grid_and_time_signature(window, monkeypatch):
    ed = window.timeline
    # Quarter-beat grid: the split menu offers the nearest quarter beat as well as the downbeat.
    ed.grid_box.setCurrentIndex(ed.grid_box.findData(4))
    assert window._loaded.beats.subdivision == 4 and ed.canvas.subdivision == 4
    acts = _menu_actions(ed, monkeypatch, "shots", 2.6)
    assert "Split shot at nearest ¼ beat 0:02.6" in acts
    acts["Split shot at nearest ¼ beat 0:02.6"].trigger()
    assert ed.tl.shots[1].end == 2.625
    # Shot lengths step by the grid and take fractions.
    ed.select_shot(1)
    assert ed.inspector.h_beats.singleStep() == 0.25 and ed.inspector.h_beats.value() == 1.25
    ed.inspector.h_beats.setValue(1.5)
    assert ed.tl.shots[1].end == 2.75
    # Section boundaries snap to the grid while dragged.
    ed.add_section(4.0)
    ed._drag_boundary(1, 5.13, True)
    assert window._loaded.sections[1].start == 5.125
    # A section's own time signature moves its downbeats.
    ed.select_section(1)
    ed.inspector.s_meter.setCurrentText("3/4")
    ed.inspector._meter_edited()
    assert window._loaded.sections[1].time_signature == "3/4"
    assert str(ed.tl.sections[1].meter) == "3/4" and str(ed.tl.sections[0].meter) == "4/4"
    # The project's time signature is on the Beats & transitions tab.
    window.edit.time_sig.setCurrentText("6/8")
    assert window.project_from_widgets().beats.time_signature == "6/8"
    ed.canvas.grab()  # paints the grid without errors


def test_typing_a_clip_start_keeps_focus_and_commits_once(window, media):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    ed = window.timeline
    window.show()
    window.activateWindow()
    QTest.qWaitForWindowActive(window)
    ed.assign_clips(0, 0, [str(media / "a.mp4")])
    ed.select_shot(0)
    start = ed.inspector.findChild(QtWidgets.QDoubleSpinBox, "slot0.start")
    start.setFocus()
    assert QtWidgets.QApplication.focusWidget() in (start, start.lineEdit())
    start.lineEdit().selectAll()
    builds = []
    ed.inspector.changed.connect(lambda *_: builds.append(1))
    QTest.keyClicks(start.lineEdit(), "1.5")  # used to rebuild the sidebar after the first digit
    assert builds == [] and start.text().startswith("1.5")
    QTest.keyClick(start.lineEdit(), Qt.Key_Return)
    assert len(builds) == 1
    assert window._loaded.sections[0].shots[0].slots[0].start == 1.5
    # The sidebar was rebuilt, but the new field has the focus, so typing carries on.
    again = ed.inspector.findChild(QtWidgets.QDoubleSpinBox, "slot0.start")
    assert QtWidgets.QApplication.focusWidget() in (again, again.lineEdit())
    QTest.keyClick(again.lineEdit(), Qt.Key_Backspace)  # deleting a digit no longer commits either
    assert len(builds) == 1


def test_number_fields_commit_when_finished(window):
    ins = window.timeline.inspector
    for spin in (ins.s_bpm, ins.s_every, ins.h_beats, ins.h_dur):
        assert not spin.keyboardTracking()


def _long_clip(window, media, tmp_path):
    import shutil

    src = tmp_path / "long.mp4"
    shutil.copy(media / "a.mp4", src)  # 5 s at 25 fps
    window.add_clip_paths([str(src)])
    row = window.clip_list.count() - 1
    window.clip_list.set_clip(row, window.clip_at(row).__class__(str(src), beats=[1.0, 3.0]))
    return src, row


def test_cuts_are_marked_first_and_only_written_on_commit(window, media, tmp_path):
    src, row = _long_clip(window, media, tmp_path)
    dlg = window.open_clip_beats(row)
    assert dlg.cut_btn.isVisibleTo(dlg) and not dlg.commit_btn.isEnabled()
    dlg.seek(2.013)  # snapped to the start of the frame on screen
    assert dlg.split_point() == 2.0
    assert dlg.toggle_cut() == ("added", 2.0)
    dlg.seek(3.6)
    dlg.toggle_cut()
    dlg.seek(1.0)
    dlg.toggle_cut()
    assert dlg.strip.cuts == [1.0, 2.0, 3.6] and dlg.commit_btn.isEnabled()
    assert dlg.toggle_cut() == ("removed", 1.0)  # C on a cut frame takes it away again
    assert dlg.strip.remove_cut_near(dlg.strip.x_at(3.6)) == 3.6  # as right-click > Remove cut does
    dlg.seek(3.6)
    dlg.toggle_cut()
    assert sorted(p.name for p in tmp_path.glob("*.mp4")) == ["long.mp4"]  # nothing written yet
    asked = []
    dlg.ask = lambda title, text: asked.append(text) or False  # "No" keeps the cuts pending
    assert not dlg.commit(wait=True)
    assert "3 clips" in asked[0] and dlg.strip.cuts == [2.0, 3.6]
    dlg.ask = lambda title, text: True
    assert dlg.commit(wait=True)
    names = [window.clip_at(i).path for i in range(window.clip_list.count())]
    assert names[row:] == [str(tmp_path / f"long_{x}.mp4") for x in "abc"]
    assert [window.clip_at(row + k).beats for k in range(3)] == [[1.0], [1.0], []]
    assert src.exists()  # the original is kept
    assert dlg.index == row and "long_a.mp4" in dlg.title.text() and dlg.strip.cuts == []


def test_cancel_cuts_discards_them_and_cuts_wait_per_clip(window, media, tmp_path):
    src, row = _long_clip(window, media, tmp_path)
    window.add_clip_paths([str(media / "b.mp4")])
    dlg = window.open_clip_beats(row)
    dlg.seek(2.0)
    dlg.toggle_cut()
    dlg.show_clip(row + 1)
    assert dlg.strip.cuts == [] and not dlg.commit_btn.isEnabled()
    dlg.show_clip(row)
    assert dlg.strip.cuts == [2.0]  # still pending on its own clip
    dlg.cancel_cuts()
    assert dlg.strip.cuts == [] and not dlg.cancel_cuts_btn.isEnabled()
    dlg.seek(2.0)
    dlg.toggle_cut()
    asked = []
    dlg.ask = lambda title, text: asked.append(text) or False
    dlg.accept()  # closing with cuts pending asks before dropping them
    assert dlg.isVisible() and "1 uncommitted cut" in asked[0]
    dlg.ask = lambda title, text: True
    dlg.reject()
    assert not dlg.isVisible()
    assert window.clip_list.count() == row + 2
    assert sorted(p.name for p in tmp_path.glob("*.mp4")) == ["long.mp4"]


def test_commit_runs_in_the_background_and_holds_navigation(window, media, tmp_path):
    from PySide6.QtTest import QTest

    src, row = _long_clip(window, media, tmp_path)
    dlg = window.open_clip_beats(row)
    dlg.ask = lambda title, text: True
    dlg.seek(2.5)
    dlg.toggle_cut()
    assert dlg.commit() and dlg.splitting and not dlg.cut_btn.isEnabled()
    for _ in range(600):
        if not dlg.splitting:
            break
        QTest.qWait(50)
    assert not dlg.splitting
    assert [window.clip_at(i).path for i in range(row, window.clip_list.count())] == [
        str(tmp_path / n) for n in ("long_a.mp4", "long_b.mp4")]
    dlg.reject()  # closing the dialog keeps committed cuts
    assert any(c.path.endswith("long_b.mp4") for c in window.project_from_widgets().clips)


def test_section_variety_override(window):
    from PySide6.QtCore import Qt

    ed = window.timeline
    ed.select_section(0)
    box = ed.inspector.s_variety["lengths"]
    assert box.checkState() == Qt.PartiallyChecked  # follows the project
    box.setCheckState(Qt.Checked)
    assert window._loaded.sections[0].variety.lengths is True
    box.setCheckState(Qt.PartiallyChecked)
    assert window._loaded.sections[0].variety is None


def test_logo_opener_and_watermark_settings_round_trip(window, tmp_path):
    ex = window.extras
    ex.intro_box.setChecked(True)
    ex.intro_pick.setText("intro.mp4")
    assert not ex.intro_fade.isEnabled()  # a clip plays as it is
    ex.intro_pick.setText("logo.svg")
    assert ex.intro_fade.isEnabled() and "Logo opener" in ex.intro_hint.text()
    ex.intro_dur.setValue(4)
    ex.intro_scale.setValue(30)
    ex.intro_bg.setText("#101010")
    ex.wm_box.setChecked(True)
    ex.wm_pick.setText("logo.png")
    window._select(ex.wm_pos, "top-left")

    p = window.project_from_widgets()
    assert (p.intro.path, p.intro.duration, p.intro.fade, p.intro.scale, p.intro.background) == \
        ("logo.svg", 4.0, None, 0.3, "#101010")  # an unchanged fade stays at its default
    assert p.overlays[0].options["position"] == "top-left"
    save_project(p, tmp_path / "logo.toml")
    window.open_project(str(tmp_path / "logo.toml"))
    assert ex.intro_scale.value() == 30 and ex.intro_dur.value() == 4 and ex.intro_bg.text() == "#101010"
    assert ex.wm_pos.currentData() == "top-left" and ex.wm_pos.currentText() == "Top left corner"


def test_suggest_sections_dialog_and_apply(window, app):
    from ezmvm.gui.section_suggest import SectionSuggestDialog
    from ezmvm.song import SectionOptions, SuggestedSection

    found = [SuggestedSection(0.0, 4.0, 0, 2, "A", "low", 0.0, 1),
             SuggestedSection(4.0, 6.0, 2, 1, "B", "high", 1.0, 1),
             SuggestedSection(6.0, 8.0, 3, 1, "A", "low", 0.0, 2)]
    asked: list[SectionOptions] = []

    def analyse(opts):
        asked.append(opts)
        if opts.phrase == 8:
            raise ValueError("no luck")
        return found
    dlg = SectionSuggestDialog(None, analyse, pinned=3)
    assert dlg.table.rowCount() == 3 and dlg.table.item(1, 2).text() == "B1 · high"
    assert "3 sections, 2 kinds (A, B)" in dlg.status.text() and dlg.apply_btn.isEnabled()
    dlg.sensitivity.setValue(0.9)
    assert asked[-1].sensitivity == 0.9
    dlg.phrase.setCurrentIndex(dlg.phrase.findData(8))
    assert "no luck" in dlg.status.text() and not dlg.apply_btn.isEnabled()

    class Fake:
        suggestions = found

        def exec(self):
            return 1
    ed = window.timeline
    window._loaded.sections[0].layout = "triptych"
    assert ed.suggest_sections(Fake())
    secs = window._loaded.sections
    assert [(s.name, s.start, s.group, s.energy, s.layout) for s in secs] == [
        ("A1 · low", 0.0, "A", "low", "triptych"), ("B1 · high", 4.0, "B", "high", "triptych"),
        ("A2 · low", 6.0, "A", "low", "triptych")]
    assert [s.name for s in ed.tl.sections] == ["A1 · low", "B1 · high", "A2 · low"]

    # The inspector shows and edits what was found.
    ed.select_section(1)
    assert ed.inspector.s_group.text() == "B" and ed.inspector.s_energy.currentData() == "high"
    ed.inspector.s_energy.setCurrentIndex(ed.inspector.s_energy.findData("mid"))
    ed.inspector.s_group.setText("c")
    ed.inspector.s_group.editingFinished.emit()
    assert (secs[1].energy, secs[1].group) == ("mid", "C")

    ed.undo()
    ed.undo()
    ed.undo()  # back to the single section from before
    assert [s.name for s in window._loaded.sections] == ["Verse"]


def test_export_timeline_button(window, media, tmp_path):
    pytest.importorskip("opentimelineio")
    window.add_clip_paths([str(media / "a.mp4"), str(media / "b.mp4")])
    result = window.export_timeline(str(tmp_path / "cut.otio"))
    assert result is not None and result.path.exists() and result.format == "otio"
    assert "Exported" in window.status.text() and window.export_btn.isEnabled()


def test_suggest_sections_with_style_presets(window, app):
    from ezmvm.gui.section_suggest import SectionSuggestDialog
    from ezmvm.song import SuggestedSection

    found = [SuggestedSection(0.0, 4.0, 0, 2, "A", "low", 0.0, 1),
             SuggestedSection(4.0, 6.0, 2, 1, "B", "high", 1.0, 1),
             SuggestedSection(6.0, 8.0, 3, 1, "A", "low", 0.0, 2)]
    dlg = SectionSuggestDialog(None, lambda o: found)
    assert dlg.style_sections  # on by default
    dlg.style_box.setChecked(False)
    assert not dlg.style_sections

    class Fake:
        suggestions = found
        style_sections = True

        def exec(self):
            return 1
    ed = window.timeline
    assert ed.suggest_sections(Fake())
    secs = window._loaded.sections
    assert secs[0].preset and secs[0].preset == secs[2].preset and secs[1].preset
    assert secs[0].every > secs[1].every  # calm A cuts slower than intense B
    before = [s.preset for s in secs]

    # The inspector shows the group's preset; picking another restyles the whole group (one undo step).
    ed.select_section(2)
    box = ed.inspector.s_preset
    assert box.currentData() == secs[2].preset
    box.setCurrentIndex(box.findData("Rapid fire"))
    box.activated.emit(box.currentIndex())
    assert [s.preset for s in window._loaded.sections] == ["Rapid fire", before[1], "Rapid fire"]
    assert window._loaded.sections[0].every == 2
    ed.undo()
    assert [s.preset for s in window._loaded.sections] == before


def test_effects_editor_builds_controls_for_every_effect(app):
    from ezmvm.config import EffectSpec
    from ezmvm.gui.effects_editor import EffectsEditor
    from ezmvm.plugins import default_registry

    reg = default_registry()
    ed = EffectsEditor(reg)
    assert set(ed.boxes) == set(reg.names("effects"))
    assert set(ed.controls["beat_shake"]) == {"on", "amount", "decay", "speed", "rotate"}
    ed.set_specs([EffectSpec("beat_shake", {"amount": 0.025}), EffectSpec("beat_pop", {"bounce": 0.3})])
    assert {s.type: s.options for s in ed.specs()} == {"beat_pop": {"bounce": 0.3},
                                                        "beat_shake": {"amount": 0.025}}


def test_play_restarts_from_the_clicked_point(window):
    ed = window.timeline
    ed.seek(3.0)  # what a click on the ruler or waveform does
    assert ed.canvas.play_start.at == 3.0 and ed.canvas.playhead == 3.0
    ed.canvas.grab()  # paints the start marker
    ed.canvas.playhead = 7.0  # playback ran on and paused here
    if ed.player is None:
        pytest.skip("no audio playback on this machine")
    ed.toggle_play()
    assert ed.canvas.playhead == 3.0
    ed.toggle_play()
    ed.seek(5.0)
    assert ed.canvas.play_start.at == 5.0


def test_layout_change_repairs_continued_slots_instead_of_freezing(window):
    """A layout change that leaves the next shot continuing a slot that's gone used to make every later
    edit (even dragging a section boundary) fail with a composition warning. Now the link is dropped."""
    from ezmvm.config import SlotSpec
    ed = window.timeline
    ed.select_shot(1)
    ed.inspector.h_layout.setCurrentText("wide_left")
    ed.select_shot(2)
    ed.inspector.h_layout.setCurrentText("split")
    p = window._loaded
    p.sections[0].shots[2].layout = None
    p.sections[0].shots[2].slots = [SlotSpec(follow="narrow")]
    ed.refresh()
    assert ed.tl.shots[2].slots[0].follow == "narrow"
    ed.select_shot(1)
    ed.inspector.h_layout.setCurrentText("split")
    assert ed.tl.shots[1].layout == "split" and ed.tl.shots[2].slots[0].follow is None
    assert "no longer continues 'narrow'" in ed.status.text()
    ed.add_section(4.0)
    ed._drag_boundary(1, 5.0, True)
    assert [s.start for s in ed.tl.sections] == [0.0, 5.0]


def test_an_edit_the_timeline_cannot_build_is_undone(window):
    ed = window.timeline
    before = window._loaded.sections[0].layout
    assert not ed.apply(lambda p, tl: setattr(p.sections[0], "layout", "no_such_layout"))
    assert window._loaded.sections[0].layout == before
    assert "undone" in ed.status.text() and ed.tl is not None


def test_boundary_drag_snaps_to_the_grid(window):
    """Dragged boundaries land on the toolbar grid (here beats, every 0.5 s), however far the pointer is."""
    ed = window.timeline
    ed.add_section(4.0)
    ed.grid_box.setCurrentIndex(ed.grid_box.findData(1))
    ed._drag_boundary(1, 5.2, True)
    assert window._loaded.sections[1].start == 5.0
    ed._drag_boundary(1, 5.3, True)
    assert window._loaded.sections[1].start == 5.5


def test_slot_edit_on_a_generated_shot_keeps_the_picked_clip(window, media):
    ed = window.timeline
    ed.add_clips_cb([str(media / "a.mp4"), str(media / "talk.mp4")])
    ed.footage_box.setChecked(True)
    picked = ed.tl.shots[2].slots[0].clip
    assert picked is not None and ed.tl.shots[2].spec_index is None
    ed.select_shot(2)
    ed.inspector.findChild(QtWidgets.QCheckBox, "slot0.sync").setChecked(False)
    spec = window._loaded.sections[0].shots[2].slots[0]
    assert spec.sync is False and spec.clip is not None and ed.tl.shots[2].slots[0].clip == picked


def test_song_trim_boxes_step_a_tenth_of_a_second(window):
    assert window.media.audio_start.singleStep() == 0.1
    assert window.media.audio_end.singleStep() == 0.1


def test_arrow_keys_step_the_play_start_along_the_grid(window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    ed = window.timeline
    canvas = ed.canvas
    beats, downs = ed.tl.beats, ed.tl.downbeats
    ed.seek(float(beats[2]))
    QTest.keyClick(canvas, Qt.Key.Key_Right)
    assert canvas.play_start.at == pytest.approx(beats[3]) and canvas.playhead == canvas.play_start.at
    QTest.keyClick(canvas, Qt.Key.Key_Left)
    QTest.keyClick(canvas, Qt.Key.Key_Left)
    assert canvas.play_start.at == pytest.approx(beats[1])
    QTest.keyClick(canvas, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert canvas.play_start.at == pytest.approx(beats[1] + (beats[2] - beats[1]) / 8)
    ed.seek(float(downs[0]))
    QTest.keyClick(canvas, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    assert canvas.play_start.at == pytest.approx(downs[1])
    QTest.keyClick(canvas, Qt.Key.Key_Right, Qt.KeyboardModifier.MetaModifier)  # Ctrl on a Mac keyboard
    assert canvas.play_start.at == pytest.approx(downs[2])


def test_zoom_buttons_keep_the_playhead_in_view(window):
    ed = window.timeline
    window.resize(1000, 700)
    window.show()
    ed.seek(ed.tl.duration * 0.6)
    ed.zoom(4.0)
    bar = ed.scroll_area.horizontalScrollBar()
    view = ed.scroll_area.viewport().width()
    x = ed.canvas.x_at(ed.canvas.playhead)
    assert bar.maximum() > bar.value() > 0  # not pinned at either end, so it can be centred
    assert abs(x - (bar.value() + view / 2)) <= 2


def test_key_beats_in_the_timeline(window, tmp_path):
    ed = window.timeline
    ed.canvas.playhead = 2.03
    ed.toggle_key_beat(ed.canvas.playhead)          # K: add one at the playhead
    assert window._loaded.beats.key_beats == [2.03]
    assert ed.canvas.key_beats == [2.03]
    assert 2.03 in [round(s.start, 3) for s in ed.tl.shots]  # a key beat forces a cut
    assert 2.03 in np.round(ed.tl.beats, 3) and ed.tl.sections[0].lead_until == 2.03  # the lead-up comes before it
    ed.nudge_key_beat(-0.01)                          # [
    assert window._loaded.beats.key_beats == [2.02]
    ed._drag_key(0, 2.5, False)
    ed._drag_key(0, 2.51, True)
    assert window._loaded.beats.key_beats == [2.51]
    ed.undo()
    assert window._loaded.beats.key_beats == [2.02]
    menu = ed.context_menu("ruler", 2.02)
    assert any(a.text().startswith("Remove key beat") for a in menu.actions())
    ed.toggle_key_beat(2.02)
    assert window._loaded.beats.key_beats == [] and ed.canvas.key_beats == []
    ed.toggle_key_beat(3.0)
    save_project(window.project_from_widgets(), tmp_path / "k.toml")
    assert load_project(tmp_path / "k.toml").beats.key_beats == [3.0]


def test_steady_beats_toggle_tempo_and_tap(window):
    """Steady beats (Kristen, 2026-12-06): the toolbar switches the song to an evenly spaced grid from the key
    beats; its tempo box and tap tempo set the song's tempo, a tap near the detected tempo takes that one."""
    import numpy as np

    ed = window.timeline
    p = window._loaded
    p.sections = []  # the fixture's section has its own BPM grid, which would win
    ed.refresh()
    ed.steady_box.setChecked(True)
    assert p.beats.grid == "steady" and ed.tempo_box.isEnabled()
    beats = np.concatenate([s.beats for s in ed.tl.sections])
    assert np.allclose(np.diff(beats), np.diff(beats)[0], atol=1e-6)
    ed.tempo_box.setValue(100)
    assert p.beats.bpm == 100
    beats = np.concatenate([s.beats for s in ed.tl.sections])
    assert np.allclose(np.diff(beats), 0.6)
    ed.undo()
    assert p.beats.bpm is None and ed.tempo_box.value() == 0
    for i in range(6):  # 118 BPM, close to the click track's 120: takes the detected tempo
        ed.canvas.playhead = 1.0 + 60 / 118 * i
        ed.tap()
    assert abs(p.beats.bpm - 120) < 0.5 and not p.sections
    ed.steady_box.setChecked(False)
    assert p.beats.grid == "detected"


def test_one_detect_beats_button_that_becomes_re_detect(window, tmp_path):
    """Kristen (2026-12-06): "Detect beats" and the Timeline's "Re-detect beats" did the same job (the first only
    showed the tempo; the Timeline analysed separately). One button now, shared, renamed once beats exist."""
    from PySide6.QtWidgets import QToolButton

    assert window.analyse_btn.text() == "Re-detect beats"  # the Timeline tab analysed the song on opening
    assert not [b for b in window.timeline.findChildren(QToolButton) if "detect" in b.text().lower()]
    assert "BPM" in window.edit.bpm_label.text()
    first = window.timeline.analysis
    window.analyse()
    assert window.timeline.analysis is not first and window.analyse_btn.text() == "Re-detect beats"
    window.new_project(ask=lambda: None)
    assert window.analyse_btn.text() == "Detect beats" and window.edit.bpm_label.text() == "Not analysed yet."


def test_arrow_keys_step_through_the_lead_up(window):
    p = window._loaded
    p.sections, p.beats.key_beats = [], [3.0]
    ed = window.timeline
    ed.refresh()
    lead = ed.tl.sections[0].lead_beats
    assert len(lead) >= 4
    ed.canvas.grab()  # paints the lead-up's beats and bar numbers (0, -1...)
    ed.seek(3.0)
    ed.step(-1)
    assert abs(ed.canvas.playhead - lead[-1]) < 1e-6


def test_zoom_shortcuts_like_a_browser(window):
    from PySide6.QtGui import QKeySequence, QShortcut

    from ezmvm.gui.timeline_editor import ZOOM_IN_KEYS, ZOOM_OUT_KEYS

    ed = window.timeline
    shortcuts = {sc.key().toString(): sc for sc in ed.findChildren(QShortcut)}
    for key in ZOOM_IN_KEYS + ZOOM_OUT_KEYS:
        assert QKeySequence(key).toString() in shortcuts
    pps = ed.canvas.pps
    shortcuts[QKeySequence("Ctrl+=").toString()].activated.emit()
    assert ed.canvas.pps > pps
    shortcuts[QKeySequence("Ctrl+-").toString()].activated.emit()
    assert abs(ed.canvas.pps - pps) < 1e-6


def test_clip_beats_long_status_wraps_without_widening(window, media):
    window.add_clip_paths([str(media / "bounce.mp4")])
    dlg = window.open_clip_beats(0)
    before = dlg.minimumSizeHint().width()
    names = ", ".join(f"a_rather_long_clip_name_part{i:02d}.mp4" for i in range(40))
    dlg.status.setText(f"Cut into 40 clips: {names}.")
    assert dlg.status.wordWrap()
    assert dlg.minimumSizeHint().width() == before
    dlg.close()


def test_slot_align_dropdown(window, media):
    from PySide6.QtWidgets import QComboBox

    ed = window.timeline
    ed.select_shot(0)
    ed.inspector.h_layout.setCurrentText("triptych")
    ed.assign_clips(0, 0, [str(media / "a.mp4")])
    align = ed.inspector.findChild(QComboBox, "slot0.align")
    assert align.currentData() is None and align.findData("center") < 0  # fresh clips: Center is the default
    align.setCurrentIndex(align.findData("right"))
    assert window.project_from_widgets().sections[0].shots[0].slots[0].align == "right"
    assert ed.tl.shots[0].slots[0].align == "right"
    assert ed.inspector.findChild(QComboBox, "slot0.align").currentData() == "right"  # survives the rebuild


def test_shot_groups_collapse_and_stay_collapsed(window):
    """Kristen: the inspector's Effects group and each slot group collapse, and stay so when the selection changes."""
    from ezmvm.gui.timeline_editor import SlotEditor
    ed = window.timeline
    ins = ed.inspector
    ed.select_shot(0)
    fx = ins.h_fx_box
    assert fx.is_expanded() and fx.body.isVisibleTo(ins)
    fx.header.click()
    assert not fx.is_expanded() and not fx.body.isVisibleTo(ins) and fx.isVisibleTo(ins)
    slot = ins.findChildren(SlotEditor)[0]
    name = slot.title()
    slot.header.click()
    assert not slot.is_expanded()
    ed.select_shot(1)  # the slot groups are rebuilt; the remembered state is applied to them
    assert not fx.is_expanded()
    for box in (b for b in ins.findChildren(SlotEditor) if b.isVisibleTo(ins)):
        assert box.is_expanded() == (box.title() != name)
    fx.header.click()
    ed.select_shot(0)
    assert fx.is_expanded()


def test_fill_empty_slots_fills_only_the_selected_section(window, media):
    from ezmvm.config import SectionSpec as Spec
    ed = window.timeline
    window.add_clip_paths([str(media / "a.mp4"), str(media / "b.mp4")])
    ed.apply(lambda p, tl: p.sections.append(Spec("Chorus", 2.0, bpm=120, first_beat=2.0)))
    assert len(ed.tl.sections) == 2
    assert ed.fill_btn.text() == "Fill empty slots"
    ed.select_section(1)
    assert ed.fill_btn.text() == "Fill empty slots in Chorus" and "Chorus" in ed.fill_btn.toolTip()
    ed.fill_empty_slots()
    assert "in Chorus" in ed.status.text()
    shots = ed.tl.shots
    assert all(sl.clip for s in shots if s.section == 1 for sl in s.slots)
    assert all(s.spec_index is None for s in shots if s.section == 0)
    assert not ed.base().sections[0].shots
    ed.clear_selection()  # Esc
    assert ed.fill_btn.text() == "Fill empty slots" and ed.canvas.selected_section is None
    ed.fill_empty_slots()
    assert all(s.spec_index is not None and all(sl.clip for sl in s.slots) for s in ed.tl.shots)

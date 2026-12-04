import numpy as np
import pytest

from ezmvm.storage import load_project, project_from_dict, project_to_dict, save_project
from ezmvm.config import TEMPLATE, tomllib
from ezmvm.plugins import PluginError, Registry, Transition, default_registry


def test_template_parses_and_round_trips(tmp_path):
    p = project_from_dict(tomllib.loads(TEMPLATE))
    save_project(p, tmp_path / "p.toml")
    assert project_to_dict(load_project(tmp_path / "p.toml")) == project_to_dict(p)


def test_unknown_keys_are_rejected():
    with pytest.raises(ValueError, match="bpmm"):
        project_from_dict({"beats": {"bpmm": 3}})


def test_builtins_load_through_entry_points():
    reg = default_registry()
    assert {"cut", "fade", "slideleft"} <= set(reg.names("transitions"))
    assert "spectral" in reg.names("beat_detectors")
    assert "watermark" in reg.names("overlays")
    assert not reg.load_errors


def test_third_party_registration():
    reg = Registry()

    @reg.register
    class Spin(Transition):
        name = "spin"

        def filter(self, left, right, out, offset, duration):
            return f"[{left}][{right}]xfade=transition=radial:offset={offset}:duration={duration}[{out}]"

    assert reg.create("transitions", "spin").filter("a", "b", "c", 1, 0.5).startswith("[a][b]")
    with pytest.raises(PluginError, match="Available: spin"):
        reg.get("transitions", "nope")


def test_sections_round_trip(tmp_path):
    raw = tomllib.loads("""
[audio]
path = "song.mp3"
[[sections]]
name = "Verse"
start = 0.0
bpm = 120
  [[sections.shots]]
  beats = 4
  layout = "triptych"
  slots = [{ label = "a" }, { clip = "x.mp4", start = 3.0 }, { label = "c", color = "#ff0000" }]
[[sections]]
name = "Chorus"
start = 30.0
""")
    raw["transitions"] = {"layout_change": []}
    p = project_from_dict(raw)
    assert p.sections[0].shots[0].slots[1].clip == "x.mp4"
    save_project(p, tmp_path / "p.toml")
    back = load_project(tmp_path / "p.toml")
    assert project_to_dict(back) == project_to_dict(p)
    assert back.transitions.layout_change == []  # "off" must survive a save


def test_layout_panels_tile_the_frame():
    reg = default_registry()
    for name in reg.names("layouts"):
        layout = reg.create("layouts", name)
        panels = layout.panels(1920, 1080)
        covered = np.zeros((1080, 1920), bool)  # panels may overlap (an inset over a background)
        for p in panels:
            covered[p.y:p.y + p.h, p.x:p.x + p.w] = True
        assert covered.all(), name
        assert {p.slot for p in panels} == set(range(len(layout.slots))), name
        assert all(p.w % 2 == 0 and p.x + p.w <= 1920 for p in panels), name

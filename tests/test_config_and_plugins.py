import pytest

from ezmvm.config import TEMPLATE, Project, tomllib
from ezmvm.plugins import PluginError, Registry, Transition, default_registry


def test_template_parses_and_round_trips(tmp_path):
    p = Project.from_dict(tomllib.loads(TEMPLATE))
    p.save(tmp_path / "p.toml")
    assert Project.load(tmp_path / "p.toml").to_dict() == p.to_dict()


def test_unknown_keys_are_rejected():
    with pytest.raises(ValueError, match="bpmm"):
        Project.from_dict({"beats": {"bpmm": 3}})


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

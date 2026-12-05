"""Section style presets: one per repeat group, chosen by energy, applied as ordinary section settings."""

import numpy as np
import pytest

from ezmvm import presets as ps
from ezmvm.choreography import ENERGY_LEVELS, Clip, Project, SectionSpec, SectionVariety
from ezmvm.cli import main
from ezmvm.media import ProbeCatalog
from ezmvm.patterns import builtin_patterns
from ezmvm.plugins import default_registry
from ezmvm.storage import load_project, parse_project, project_to_dict, save_project
from ezmvm.timeline import build_timeline

REG = default_registry()


def song(*groups, seed=None):
    """Sections like auto sections makes them, from ('A', 'low') pairs; None for a lead-in."""
    p = Project()
    p.sequencer.seed = seed
    seen: dict[str, int] = {}
    for k, g in enumerate(groups):
        if g is None:
            p.sections.append(SectionSpec(name="Lead-in", start=8.0 * k))
            continue
        letter, energy = g
        seen[letter] = seen.get(letter, 0) + 1
        p.sections.append(SectionSpec(name=f"{letter}{seen[letter]}", start=8.0 * k, group=letter, energy=energy))
    return p


def test_builtin_presets_are_valid_and_cover_every_energy():
    presets = ps.builtin_presets()
    names = [p.name for p in presets]
    assert len(names) == len(set(names))
    patterns = {p.name for p in builtin_patterns()}
    for p in presets:
        s = p.style
        assert s.layout in REG.names("layouts")
        assert all(t in REG.names("transitions") for t in s.transitions or [])
        assert all(e.type in REG.names("effects") for e in s.effects or [])
        assert set(s.variety.patterns or []) <= patterns if s.variety else True
        assert p.summary() and p.description
    for level in ENERGY_LEVELS:
        assert sum(level in p.energy for p in presets) >= 3, level
    # The coordinator's sketch: calm sections cut slower than intense ones.
    pace = {lvl: min(p.style.every for p in presets if p.energy == (lvl,)) for lvl in ("low", "high")}
    assert pace["low"] > pace["high"]


def test_a_preset_cannot_set_timing_or_unknown_settings():
    with pytest.raises(ValueError, match="can't set start"):
        ps._parse({"presets": [{"name": "X", "start": 3.0}]})
    with pytest.raises(ValueError, match="variety.wild"):
        ps._parse({"presets": [{"name": "X", "variety": {"wild": True}}]})
    with pytest.raises(ValueError, match="energy"):
        ps._parse({"presets": [{"name": "X", "energy": ["loud"]}]})


def test_repeats_share_a_preset_and_groups_at_one_energy_differ():
    p = song(None, ("A", "mid"), ("B", "high"), ("C", "mid"), ("A", "mid"), ("B", "high"), ("D", "high"))
    picks = ps.apply_presets(p)
    assert set(picks) == {"A", "B", "C", "D"}
    assert picks["A"].name != picks["C"].name and picks["B"].name != picks["D"].name
    by_name = {s.name: s for s in p.sections}
    assert by_name["A1"].preset == by_name["A2"].preset == picks["A"].name
    assert by_name["B1"].every == by_name["B2"].every == picks["B"].style.every
    assert by_name["Lead-in"].preset is None and by_name["Lead-in"].every is None  # no energy: left alone
    for s in p.sections[1:]:
        assert s.energy in picks[s.group].energy


def test_picks_follow_the_seed():
    groups = [("A", "low"), ("B", "mid"), ("C", "high"), ("D", "mid")]
    same = [ps.assign_presets(song(*groups, seed=7)) for _ in range(2)]
    assert {g: p.name for g, p in same[0].items()} == {g: p.name for g, p in same[1].items()}
    others = {tuple(p.name for p in ps.assign_presets(song(*groups, seed=s)).values()) for s in range(12)}
    assert len(others) > 1  # another seed, another look
    assert ps.assign_presets(song(*groups), seed="3") == ps.assign_presets(song(*groups, seed=3))


def test_applying_a_preset_replaces_the_last_one_and_keeps_the_rest():
    sec = SectionSpec(name="B1", start=4.0, bpm=128, color="#ff0000", group="B", energy="high",
                      variety=SectionVariety(clips=False, swing=True))
    ps.apply_preset(sec, ps.preset_named("Triptych drive"))
    assert (sec.layout, sec.pattern, sec.every) == ("triptych", "alternate", 2) and sec.effects
    ps.apply_preset(sec, ps.preset_named("Slow burn"))
    assert (sec.layout, sec.pattern, sec.effects, sec.every) == ("single", None, None, 8)
    assert sec.transitions == ["fade", "dissolve"] and sec.preset == "Slow burn"
    assert (sec.name, sec.start, sec.bpm, sec.color) == ("B1", 4.0, 128, "#ff0000")
    assert sec.variety is not None
    assert (sec.variety.clips, sec.variety.swing, sec.variety.layouts) == (False, True, True)
    # Changing a preset never changes the library's copy.
    sec.transitions.append("cut")
    assert ps.preset_named("Slow burn").style.transitions == ["fade", "dissolve"]


def test_set_a_groups_preset_or_clear_it():
    p = song(("A", "low"), ("B", "high"), ("A", "low"))
    assert ps.apply_preset_to_group(p, 2, "Rapid fire") == [0, 2]
    assert [s.preset for s in p.sections] == ["Rapid fire", None, "Rapid fire"]
    ps.apply_preset_to_group(p, 0, None)
    assert p.sections[0].preset is None and p.sections[0].every is None and p.sections[0].variety is None
    with pytest.raises(ValueError, match="Unknown section preset"):
        ps.apply_preset_to_group(p, 1, "Nope")


def test_preset_label_is_saved():
    p = song(("A", "high"))
    ps.apply_presets(p)
    back = parse_project(__import__("tomli_w").dumps(project_to_dict(p)))
    assert back.sections[0].preset == p.sections[0].preset and back.sections[0].effects == p.sections[0].effects


@pytest.mark.parametrize("name", [p.name for p in ps.builtin_presets()])
def test_every_preset_builds_a_timeline(name):
    p = song(("A", "mid"))
    p.beats.min_shot = 0.25
    ps.apply_preset(p.sections[0], ps.preset_named(name))
    beats = np.arange(0.0, 32.0, 0.5)
    tl = build_timeline(p, beats, 32.0, REG, footage=False, catalog=ProbeCatalog())
    assert tl.shots and tl.shots[-1].end == pytest.approx(32.0)


@pytest.mark.parametrize("seed", range(4))
def test_a_repeat_shows_other_stretches_than_its_earlier_repeats(media, seed):
    p = song(("A", "mid"), ("B", "low"), ("A", "mid"), seed=seed)
    p.clips = [Clip(str(media / n)) for n in ("a.mp4", "talk.mp4")]  # 5 s and 6 s: room for other stretches
    for k, s in enumerate(p.sections):
        s.start = 1.0 * k
    for s in p.sections:
        ps.apply_preset(s, ps.preset_named("Afterglow"))
        s.every = 2  # two half-second shots per section
    tl = build_timeline(p, np.arange(0.0, 3.0, 0.25), 3.0, REG, footage=True, catalog=ProbeCatalog())
    first = {(sl.clip, round(sl.start, 2)) for sh in tl.shots if sh.section == 0 for sl in sh.slots}
    again = {(sl.clip, round(sl.start, 2)) for sh in tl.shots if sh.section == 2 for sl in sh.slots}
    assert first and again and not first & again  # clips may come back, the same stretch doesn't


def test_cli_lists_shows_and_applies(tmp_path, capsys):
    assert main(["presets", "--list"]) == 0
    assert "Rapid fire" in capsys.readouterr().out
    path = tmp_path / "p.toml"
    save_project(song(("A", "low"), ("B", "high"), ("A", "low")), path)
    assert main(["presets", str(path)]) == 0
    assert "--apply" in capsys.readouterr().out and load_project(path).sections[0].preset is None
    assert main(["presets", str(path), "--apply"]) == 0
    secs = load_project(path).sections
    assert secs[0].preset and secs[0].preset == secs[2].preset and secs[1].preset
    assert main(["presets", str(path), "--set", "b=Flash"]) == 0
    assert load_project(path).sections[1].preset == "Flash"
    assert main(["presets", str(path), "--set", "Z=Flash"]) == 1
    save_project(Project(sections=[SectionSpec(name="Song", start=0.0)]), path)
    assert main(["presets", str(path), "--apply"]) == 1

"""[variety]: shot lengths, syncopation, swing, transitions and the Wild Card."""

import numpy as np

from ezmvm.media import ProbeCatalog
from ezmvm.storage import load_project, save_project
from ezmvm.config import Project, SectionSpec, SectionVariety, VarietySettings, effective_variety
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline

REG = default_registry()
BEATS = np.arange(0.0, 32.0, 0.5)  # 120 BPM, 64 beats = 16 bars of 4/4


def cuts(p, duration=32.0):
    return [round(s.start, 3) for s in build_timeline(p, BEATS, duration, REG, footage=False, catalog=ProbeCatalog()).shots][1:]


def project(**variety):
    p = Project()
    p.beats.min_shot = 0.25
    p.transitions.pool = ["cut"]
    for k, v in variety.items():
        setattr(p.variety, k, v)
    return p


def test_plain_grid_unchanged_when_toggles_off():
    assert cuts(project()) == [2.0 * k for k in range(1, 16)]


def test_lengths_mix_shots_but_keep_every_bar_line():
    c = cuts(project(lengths=True))
    assert set(2.0 * k for k in range(1, 16)) <= set(c)  # every unit boundary still cuts
    gaps = {round(b - a, 3) for a, b in zip([0.0] + c, c + [32.0])}
    assert gaps <= {0.5, 1.0, 1.5, 2.0} and len(gaps) > 1  # 1, 2, 3, 4 beats; actually varied
    assert all(abs(x * 2 - round(x * 2)) < 1e-9 for x in c)  # whole beats only


def test_same_seed_same_cuts_new_seed_new_cuts():
    a, b = project(lengths=True), project(lengths=True)
    assert cuts(a) == cuts(b)
    b.sequencer.seed = 9
    assert cuts(a) != cuts(b)


def test_syncopation_pushes_cuts_off_the_beat_but_not_phrase_lines():
    p = project(syncopation=True)
    p.sequencer.seed = 3
    c = cuts(p)
    off = [x for x in c if abs(x / 0.5 - round(x / 0.5)) > 1e-6]  # between beats (beats are 0.5 s apart)
    assert off and all(abs(x / 0.25 - round(x / 0.25)) < 1e-6 for x in off), c  # ...exactly on the half beat
    for phrase in (8.0, 16.0, 24.0):  # every 4th bar line stays on the beat
        assert phrase in c


def test_swing_moves_off_beat_cuts_later():
    p = project(syncopation=True)
    p.sequencer.seed = 3
    straight = cuts(p)
    p.variety.swing = True
    swung = cuts(p)
    assert len(straight) == len(swung)
    moved = [(a, b) for a, b in zip(straight, swung) if a != b]
    assert moved and all(abs((b - a) - 0.12 * 0.5) < 1e-6 for a, b in moved)  # 0.5 -> 0.62 of a 0.5 s beat


def test_wild_card_turns_everything_on_without_changing_toggles():
    p = project(wild=True)
    v = effective_variety(p)
    assert v.clips and v.transitions and v.lengths and v.syncopation
    assert not v.swing  # swing is the song's feel: Wild Card leaves it alone
    assert not p.variety.lengths  # the saved toggle is untouched
    p.variety.wild = False
    assert not effective_variety(p).lengths


def test_section_overrides_and_section_wild():
    p = project(lengths=True)
    p.sections = [SectionSpec("Verse", 0.0, variety=SectionVariety(lengths=False)),
                  SectionSpec("Chorus", 16.0, variety=SectionVariety(wild=True))]
    verse, chorus = (effective_variety(p, s) for s in p.sections)
    assert not verse.lengths and chorus.syncopation and chorus.lengths and not chorus.swing
    c = cuts(p)
    assert [x for x in c if x < 16.0] == [2.0 * k for k in range(1, 8)]  # verse: plain bars


def test_variety_transitions_pick_from_the_pool_only():
    p = project(transitions=True)
    p.transitions.pool = ["fade", "slideleft"]
    names = {s.transition for s in build_timeline(p, BEATS, 32.0, REG, footage=False, catalog=ProbeCatalog()).shots[:-1]}
    assert names == {"fade", "slideleft"}


def test_variety_round_trips_through_toml(tmp_path):
    p = project(lengths=True, wild=True)
    p.sections = [SectionSpec("Bridge", 0.0, variety=SectionVariety(swing=False))]
    save_project(p, tmp_path / "v.toml")
    q = load_project(tmp_path / "v.toml")
    assert q.variety == VarietySettings(lengths=True, wild=True)
    assert q.sections[0].variety == SectionVariety(swing=False)

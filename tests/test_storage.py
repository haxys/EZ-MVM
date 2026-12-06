"""Project files live in ezmvm.storage; the model in ezmvm.choreography knows nothing about them."""

import pytest

import ezmvm.config as config
from ezmvm.choreography import Project, SectionSpec, problems
from ezmvm.storage import load_project, migrate, parse_project, project_to_dict, save_project


def test_migrate_moves_beats_per_bar_without_touching_its_input():
    old = {"clip_sync": {"beats_per_bar": 3, "half_beats": False}}
    new = migrate(old)
    assert new == {"clip_sync": {"half_beats": False}, "beats": {"time_signature": "3/4"}}
    assert old == {"clip_sync": {"beats_per_bar": 3, "half_beats": False}}


def test_migrate_keeps_an_explicit_time_signature():
    assert migrate({"clip_sync": {"beats_per_bar": 3}, "beats": {"time_signature": "6/8"}})["beats"] == {
        "time_signature": "6/8"}


def test_older_files_keep_transition_lengths_in_seconds():
    assert parse_project('[transitions]\nduration = 0.3\n').transitions.unit == "seconds"
    assert parse_project('[transitions]\nunit = "beats"\nduration = 0.3\n').transitions.unit == "beats"
    assert parse_project("").transitions.unit == "beats"  # new projects follow the tempo


def test_parse_rejects_unknown_tables_and_keys():
    with pytest.raises(ValueError, match="Unknown section"):
        parse_project("[beat]\nevery = 2\n")
    with pytest.raises(ValueError, match=r"Unknown setting\(s\) in \[SectionSpec\]: bmp"):
        parse_project('[[sections]]\nname = "A"\nstart = 0.0\nbmp = 120\n')


def test_save_then_load_resolves_paths_from_the_new_folder(tmp_path):
    p = parse_project('[audio]\npath = "song.wav"\n')
    (tmp_path / "sub").mkdir()
    save_project(p, tmp_path / "sub" / "p.toml")
    assert p.base_dir == (tmp_path / "sub").resolve()
    q = load_project(tmp_path / "sub" / "p.toml")
    assert q.resolve("song.wav") == (tmp_path / "sub" / "song.wav").resolve()
    assert project_to_dict(q) == project_to_dict(p)


def test_rules_are_plain_functions_of_the_model(tmp_path):
    p = Project(base_dir=tmp_path, sections=[SectionSpec("B", 4.0), SectionSpec("A", 0.0)])
    assert "Sections must be listed in time order." in problems(p, animatic=True)
    assert p.validate(animatic=True) == problems(p, animatic=True)


def test_config_module_still_exports_the_same_classes():
    assert config.Project is Project and config.load_project is load_project

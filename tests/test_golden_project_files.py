"""Characterization tests for the project file format: loading then saving every fixture (and the shipped
example and template) writes exactly what it did when the golden was written."""

from pathlib import Path

import pytest
import tomli_w

from ezmvm.storage import load_project, project_from_dict, project_to_dict
from ezmvm.config import TEMPLATE, tomllib

HERE = Path(__file__).parent
FILES = sorted((HERE / "goldens" / "projects").glob("*.toml")) + [HERE.parent / "docs" / "examples" / "projects" / "choreography.toml"]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_round_trip_matches_golden(path, golden):
    saved = tomli_w.dumps(project_to_dict(load_project(path)))
    golden("project_files", f"{path.stem}.toml", saved)
    assert project_to_dict(project_from_dict(tomllib.loads(saved))) == project_to_dict(load_project(path))


def test_template_matches_golden(golden):
    golden("project_files", "TEMPLATE.toml", tomli_w.dumps(project_to_dict(project_from_dict(tomllib.loads(TEMPLATE)))))

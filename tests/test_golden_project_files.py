"""Characterization tests for the project file format: loading then saving every fixture (and the shipped
example and template) writes exactly what it did when the golden was written."""

from pathlib import Path

import pytest
import tomli_w

from ezmvm.config import TEMPLATE, Project, tomllib

HERE = Path(__file__).parent
FILES = sorted((HERE / "goldens" / "projects").glob("*.toml")) + [HERE.parent / "examples" / "choreography.toml"]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_round_trip_matches_golden(path, golden):
    saved = tomli_w.dumps(Project.load(path).to_dict())
    golden("project_files", f"{path.stem}.toml", saved)
    assert Project.from_dict(tomllib.loads(saved)).to_dict() == Project.load(path).to_dict()


def test_template_matches_golden(golden):
    golden("project_files", "TEMPLATE.toml", tomli_w.dumps(Project.from_dict(tomllib.loads(TEMPLATE)).to_dict()))

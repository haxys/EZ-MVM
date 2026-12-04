"""Characterization tests: every fixture project in goldens/projects resolves to exactly the timeline it did
when its golden was written. Refactors must leave these unchanged; an intended change is reviewed as a diff
of goldens/timelines (pytest --update-goldens)."""

from pathlib import Path

import numpy as np
import pytest

from ezmvm.media import ProbeCatalog
from ezmvm.storage import load_project
from ezmvm.config import Project
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline, describe

from golden_dump import timeline_json

PROJECTS = sorted((Path(__file__).parent / "goldens" / "projects").glob("*.toml"))
TIMELINE_PROJECTS = [p for p in PROJECTS if p.stem not in ("extras", "legacy_beats_per_bar")]
DURATION = 16.0
BEATS = np.arange(0.02, DURATION, 0.5)  # 120 BPM, slightly off zero like a real detector


def load(path: Path, media: Path) -> Project:
    p = load_project(path)
    p.base_dir = media  # clip paths in the fixtures name the generated test media
    return p


@pytest.fixture(autouse=True)
def _no_user_patterns(monkeypatch, tmp_path):
    monkeypatch.setenv("EZMVM_PATTERNS", str(tmp_path / "no-library.toml"))


@pytest.mark.parametrize("path", TIMELINE_PROJECTS, ids=lambda p: p.stem)
@pytest.mark.parametrize("footage", [True, False], ids=["footage", "animatic"])
def test_timeline_matches_golden(path, footage, media, golden):
    tl = build_timeline(load(path, media), BEATS, DURATION, default_registry(), footage=footage, catalog=ProbeCatalog())
    name = f"{path.stem}.{'footage' if footage else 'animatic'}"
    golden("timelines", f"{name}.txt", describe(tl).replace(str(media), "<media>") + "\n")
    golden("timelines", f"{name}.json", timeline_json(tl))

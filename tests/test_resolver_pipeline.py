"""The resolver's stages: their order, stopping part-way, and swapping a stage out."""

import numpy as np
import pytest

from ezmvm.choreography import Project
from ezmvm.footage import InMemoryCatalog
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_timeline
from ezmvm.timeline.pipeline import STAGES, Resolution, run

DURATION = 16.0
BEATS = np.arange(0.02, DURATION, 0.5)


@pytest.fixture(autouse=True)
def _no_user_patterns(monkeypatch, tmp_path):
    monkeypatch.setenv("EZMVM_PATTERNS", str(tmp_path / "no-library.toml"))


def fresh(tmp_path, footage=True) -> Resolution:
    return Resolution(Project(base_dir=tmp_path), BEATS, DURATION, default_registry(), footage, InMemoryCatalog({}))


def test_stage_order_is_the_contract():
    assert [name for name, _ in STAGES] == [
        "sections", "plan", "section patterns", "transitions", "cast", "clip sync", "time effects", "follows", "fit"]


def test_stopping_after_a_stage_leaves_later_fields_empty(tmp_path):
    r = run(fresh(tmp_path), until="sections")
    assert r.sections and len(r.keys) == len(r.sections) == len(r.varieties)
    assert not r.drafts and r.timeline is None

    r = run(fresh(tmp_path), until="transitions")
    assert r.drafts and len(r.shots) == len(r.drafts)
    assert all(not s.slots for s in r.shots) and r.timeline is None  # nothing cast yet

    r = run(fresh(tmp_path), until="cast")
    assert r.timeline is not None and all(s.slots for s in r.timeline.shots)


def test_unknown_stage_name_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no resolver stage named 'cats'"):
        run(fresh(tmp_path), until="cats")


def test_full_run_matches_build_timeline(tmp_path):
    r = run(fresh(tmp_path))
    tl = build_timeline(Project(base_dir=tmp_path), BEATS, DURATION, default_registry(), catalog=InMemoryCatalog({}))
    assert [(s.start, s.end, s.layout, s.transition) for s in r.timeline.shots] == \
        [(s.start, s.end, s.layout, s.transition) for s in tl.shots]


def test_a_stage_can_be_swapped_out(tmp_path):
    seen = []
    stages = [(name, (lambda r, n=name: seen.append(n)) if name == "clip sync" else fn) for name, fn in STAGES]
    r = run(fresh(tmp_path), stages)
    assert seen == ["clip sync"] and r.timeline is not None


def test_the_caller_chooses_the_catalog(tmp_path):
    with pytest.raises(TypeError, match="catalog"):
        build_timeline(Project(base_dir=tmp_path), BEATS, DURATION, default_registry())  # no hidden disk access

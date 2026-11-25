import numpy as np

from ezmvm.config import Clip, Project
from ezmvm.plugins import default_registry
from ezmvm.timeline import build_plan, choose_cuts


def test_choose_cuts_every_n_with_min_shot():
    beats = np.arange(0.5, 10, 0.5)
    assert choose_cuts(beats, 10.0, every=4, offset=0, min_shot=1.0) == [0.0, 2.5, 4.5, 6.5, 8.5, 10.0]
    # min_shot drops cuts that come too fast
    assert choose_cuts(beats, 10.0, every=1, offset=0, min_shot=2.0) == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]


def test_plan_lengths_cover_transitions(media):
    p = Project(base_dir=media, clips=[Clip("a.mp4"), Clip("b.mp4")])
    p.transitions.pool = ["fade", "cut"]
    p.transitions.duration = 0.4
    plan = build_plan(p, np.arange(0.5, 8, 0.5), 8.0, default_registry())
    segs = plan.segments
    assert segs[0].start == 0 and segs[-1].end == 8.0
    for s in segs[:-1]:
        expected = 0.0 if s.transition == "cut" else 0.4
        assert s.transition_duration == expected
        assert abs(s.shot.length - (s.end - s.start + s.transition_duration)) < 1e-9
    assert segs[-1].transition is None

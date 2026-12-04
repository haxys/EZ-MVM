"""Resolving a project into a Timeline. The steps live in timeline.pipeline."""

from __future__ import annotations

import numpy as np

from ..choreography import Project
from ..footage import FootageCatalog
from ..plugins import Registry
from .model import Timeline
from .pipeline import Resolution, run


def build_timeline(project: Project, detected: np.ndarray, duration: float, registry: Registry,
                   footage: bool = True, *, catalog: FootageCatalog) -> Timeline:
    """Resolve the project into a Timeline.

    `footage=False` (animatics) keeps every slot a placeholder unless it names an existing clip.
    `catalog` answers what the timeline needs to know about clip files: media.ProbeCatalog() for the files
    on disk, footage.InMemoryCatalog for tests and planning.
    """
    r = run(Resolution(project, detected, duration, registry, footage, catalog))
    assert r.timeline is not None
    return r.timeline

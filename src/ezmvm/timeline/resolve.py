"""Resolving a project into a Timeline. The steps live in timeline.pipeline."""

from __future__ import annotations

import numpy as np

from ..choreography import Project
from ..footage import FootageCatalog
from ..plugins import Registry
from ..wiring import default_catalog
from .model import Timeline
from .pipeline import Resolution, run


def build_timeline(project: Project, detected: np.ndarray, duration: float, registry: Registry,
                   footage: bool = True, catalog: FootageCatalog | None = None) -> Timeline:
    """Resolve the project into a Timeline.

    `footage=False` (animatics) keeps every slot a placeholder unless it names an existing clip.
    `catalog` answers what the timeline needs to know about clip files (default: probe the files on disk).
    """
    r = run(Resolution(project, detected, duration, registry, footage, catalog or default_catalog()))
    assert r.timeline is not None
    return r.timeline

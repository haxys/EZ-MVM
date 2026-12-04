"""Default adapters for core functions called without one.

The core (timeline, clip sync, effects) reads clip files only through a FootageCatalog. Callers that pass
their own (tests, planning tools) never reach this module; everyone else gets the files on disk. This is
the one door from the core to the FFmpeg layer, and the architecture contract in pyproject.toml names it.
"""

from __future__ import annotations

from .footage import FootageCatalog


def default_catalog() -> FootageCatalog:
    """The clip files on disk, probed with FFmpeg (results cached per file)."""
    from .media import ProbeCatalog
    return ProbeCatalog()

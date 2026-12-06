"""Footage context: what the edit needs to know about clips, without reading any files itself."""

from .catalog import SHAPES, ClipFacts, FootageCatalog, InMemoryCatalog, fits_panel, misfit_note, shape_of_size

__all__ = ["SHAPES", "ClipFacts", "FootageCatalog", "InMemoryCatalog", "fits_panel", "misfit_note", "shape_of_size"]

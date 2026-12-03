"""Plugin registry, populated from Python entry points.

Third-party packages add plugins by declaring an entry point in their pyproject.toml:

    [project.entry-points."ezmvm.transitions"]
    my_wipe = "my_package:MyWipe"          # a Plugin subclass
    my_pack = "my_package:register"        # or a function(registry) that registers several

Groups: ezmvm.transitions, ezmvm.beat_detectors, ezmvm.sequencers, ezmvm.overlays, ezmvm.layouts,
ezmvm.scene_detectors, ezmvm.visual_beat_detectors, ezmvm.effects.
"""

from __future__ import annotations

import functools
import logging
from importlib.metadata import entry_points
from typing import Any

from .base import (BeatDetector, Effect, EffectContext, Layout, Param, Segment, TimeMap, Overlay, OverlayContext, Panel, Plugin, SceneDetector, Sequencer, Shot,
                   SourceClip, Transition, TransitionContext, VisualBeatDetector, pick_peaks)

log = logging.getLogger(__name__)

GROUPS: dict[str, type[Plugin]] = {
    "transitions": Transition,
    "beat_detectors": BeatDetector,
    "sequencers": Sequencer,
    "overlays": Overlay,
    "layouts": Layout,
    "scene_detectors": SceneDetector,
    "visual_beat_detectors": VisualBeatDetector,
    "effects": Effect,
}


class PluginError(LookupError):
    pass


class Registry:
    def __init__(self) -> None:
        self._plugins: dict[str, dict[str, type[Plugin]]] = {g: {} for g in GROUPS}
        self.load_errors: list[str] = []

    def register(self, cls: type[Plugin]) -> type[Plugin]:
        """Register a plugin class (also usable as a decorator)."""
        for group, base in GROUPS.items():
            if issubclass(cls, base):
                existing = self._plugins[group].get(cls.name)
                if existing and existing is not cls:
                    log.warning("Plugin %s/%s from %s overrides %s", group, cls.name, cls.__module__,
                                existing.__module__)
                self._plugins[group][cls.name] = cls
                return cls
        raise TypeError(f"{cls!r} does not derive from a known plugin base class")

    def load_entry_points(self) -> None:
        for group in GROUPS:
            for ep in entry_points(group=f"ezmvm.{group}"):
                try:
                    obj = ep.load()
                    if isinstance(obj, type):
                        self.register(obj)
                    else:
                        obj(self)
                except Exception as exc:  # one broken plugin must not take the app down
                    msg = f"Could not load plugin '{ep.name}' ({ep.value}): {exc}"
                    log.warning(msg)
                    self.load_errors.append(msg)

    def names(self, group: str) -> list[str]:
        return sorted(self._plugins[group])

    def get(self, group: str, name: str) -> type[Plugin]:
        try:
            return self._plugins[group][name]
        except KeyError:
            choices = ", ".join(self.names(group)) or "none installed"
            raise PluginError(f"Unknown {group[:-1].replace('_', ' ')} '{name}'. Available: {choices}") from None

    def create(self, group: str, name: str, **options: Any) -> Plugin:
        return self.get(group, name)(**options)

    def describe(self, group: str) -> list[tuple[str, str]]:
        return [(n, self._plugins[group][n].description) for n in self.names(group)]


@functools.lru_cache(maxsize=1)
def default_registry() -> Registry:
    reg = Registry()
    reg.load_entry_points()
    return reg


__all__ = ["Registry", "default_registry", "PluginError", "GROUPS", "Plugin", "Transition", "BeatDetector",
           "Sequencer", "SceneDetector", "Overlay", "OverlayContext", "Shot", "SourceClip", "Layout", "Panel", "TransitionContext",
           "VisualBeatDetector", "pick_peaks", "Effect", "EffectContext", "Param", "Segment", "TimeMap"]

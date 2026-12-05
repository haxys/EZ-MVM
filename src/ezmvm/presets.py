"""Section style presets: a ready-made look (pace, layouts, transitions, effects, variety) for a section.

Auto sections (ezmvm/song/sections.py) gives each section a repeat group ("A", "B"...) and an energy level
("low", "mid", "high"). `assign_presets` uses exactly those two: each group gets one preset made for its
energy, so the second A looks like the first A (auto-fill still picks it different clips), and groups at
the same energy get different presets while there are unused ones left. Picks come from the project's seed.

Applying a preset copies its settings into the section, where they can be edited like any others;
`SectionSpec.preset` only records which one was applied. Built-in presets ship in
`ezmvm/data/section_presets.toml`.
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass
from importlib import resources

from .choreography import ENERGY_LEVELS, Project, SectionSpec, SectionVariety
from .storage import project_from_dict
from .storage.project_file import tomllib  # tomli on Python 3.10

# The section settings a preset decides. One it leaves out goes back to the default (see `apply_preset`).
STYLE_FIELDS = ("every", "layout", "pattern", "transitions", "effects")
# The variety toggles a preset decides; the others (clips, transitions, swing, wild) stay the section's.
STYLE_VARIETY = ("layouts", "lengths", "syncopation", "patterns")


@dataclass
class SectionPreset:
    name: str
    energy: tuple[str, ...]          # the energy levels it suits
    style: SectionSpec               # its settings, as a section (only STYLE_FIELDS and STYLE_VARIETY count)
    description: str = ""
    weight: float = 1.0              # how often it is picked, relative to others for the same energy

    def summary(self) -> str:
        """e.g. 'every 2 beats, triptych, alternate, pulse'."""
        s = self.style
        parts = [f"every {s.every} beats" if s.every else "project pace"]
        if s.layout != "single" or s.pattern:
            parts.append(s.layout)
        if s.pattern:
            parts.append(s.pattern)
        if s.variety and s.variety.layouts:
            parts.append("varied layouts")
        if s.transitions:
            parts.append("/".join(s.transitions))
        parts += [e.type for e in s.effects or []]
        return ", ".join(parts)


def _parse(data: dict) -> list[SectionPreset]:
    out = []
    for raw in data.get("presets", []):
        raw = dict(raw)
        name = raw.pop("name", None)
        if not name:
            raise ValueError("Every section preset needs a name")
        energy = tuple(raw.pop("energy", ENERGY_LEVELS))
        bad = [e for e in energy if e not in ENERGY_LEVELS]
        if bad:
            raise ValueError(f"Preset '{name}': energy must be low, mid or high, not {', '.join(bad)}")
        description, weight = raw.pop("description", ""), float(raw.pop("weight", 1.0))
        unknown = set(raw) - set(STYLE_FIELDS) - {"variety"}
        unknown |= {f"variety.{k}" for k in raw.get("variety", {})} - {f"variety.{k}" for k in STYLE_VARIETY}
        if unknown:
            raise ValueError(f"Preset '{name}': a preset can't set {', '.join(sorted(unknown))}")
        # Read the settings as a section, so they mean exactly what they mean in a project file.
        style = project_from_dict({"sections": [{"name": name, "start": 0.0, **raw}]}).sections[0]
        out.append(SectionPreset(name, energy, style, description, weight))
    return out


def builtin_presets() -> list[SectionPreset]:
    text = resources.files("ezmvm").joinpath("data/section_presets.toml").read_text(encoding="utf-8")
    return _parse(tomllib.loads(text))


def preset_named(name: str, presets: list[SectionPreset] | None = None) -> SectionPreset:
    for p in presets if presets is not None else builtin_presets():
        if p.name == name:
            return p
    raise ValueError(f"Unknown section preset '{name}' (run `ezmvm presets --list` to see them)")


def apply_preset(spec: SectionSpec, preset: SectionPreset) -> None:
    """Give a section a preset's style. Everything the preset decides is replaced (left-out settings go back
    to their defaults), so the result never mixes two presets. Name, timing, tempo, meter, color, pinned
    shots and the section's other variety settings stay."""
    blank = SectionSpec(name="", start=0.0)
    for attr in STYLE_FIELDS:
        setattr(spec, attr, copy.deepcopy(getattr(preset.style, attr, getattr(blank, attr))))
    v = copy.deepcopy(spec.variety) or SectionVariety()
    own = preset.style.variety or SectionVariety()
    for attr in STYLE_VARIETY:
        setattr(v, attr, copy.deepcopy(getattr(own, attr)))
    spec.variety = None if all(getattr(v, f) is None for f in vars(v)) else v
    spec.preset = preset.name


def assign_presets(project: Project, presets: list[SectionPreset] | None = None,
                   seed: int | str | None = None) -> dict[str, SectionPreset]:
    """Pick a preset for each repeat group that has an energy level, in song order. Returns {group: preset}.

    A group's energy is its first section's. Among the presets for that energy, ones no other group has yet
    come first (so A and B at the same energy look different); the pick among those is weighted and seeded
    (`seed`, default the project's `sequencer.seed`), per group, so the same seed picks the same presets.
    """
    presets = builtin_presets() if presets is None else presets
    seed = project.sequencer.seed if seed is None else seed
    picks: dict[str, SectionPreset] = {}
    used: dict[str, int] = {}
    for sec in project.sections:
        if sec.group is None or sec.energy is None or sec.group in picks:
            continue
        fits = [p for p in presets if sec.energy in p.energy]
        if not fits:
            continue
        fewest = min(used.get(p.name, 0) for p in fits)
        pool = [p for p in fits if used.get(p.name, 0) == fewest]
        rng = random.Random(f"{seed or 0}:preset:{sec.group}")
        pick = rng.choices(pool, weights=[max(p.weight, 1e-6) for p in pool])[0]
        picks[sec.group] = pick
        used[pick.name] = used.get(pick.name, 0) + 1
    return picks


def apply_presets(project: Project, presets: list[SectionPreset] | None = None,
                  seed: int | str | None = None) -> dict[str, SectionPreset]:
    """Style every section that has a repeat group and energy with its group's preset (see `assign_presets`).
    Sections without (the lead-in, hand-made sections) are left alone. Returns {group: preset}."""
    picks = assign_presets(project, presets, seed)
    for sec in project.sections:
        if sec.group in picks:
            apply_preset(sec, picks[sec.group])
    return picks


def apply_preset_to_group(project: Project, index: int, name: str | None,
                          presets: list[SectionPreset] | None = None) -> list[int]:
    """Give section `index` the preset `name`, along with every other section in its repeat group (None:
    clear the style back to defaults). Returns the indexes of the sections changed."""
    target = project.sections[index]
    members = [i for i, s in enumerate(project.sections)
               if i == index or (target.group is not None and s.group == target.group)]
    for i in members:
        sec = project.sections[i]
        if name is None:
            apply_preset(sec, SectionPreset("", ENERGY_LEVELS, SectionSpec(name="", start=0.0)))
            sec.preset = None
        else:
            apply_preset(sec, preset_named(name, presets))
    return members


__all__ = ["STYLE_FIELDS", "STYLE_VARIETY", "SectionPreset", "builtin_presets", "preset_named", "apply_preset",
           "assign_presets", "apply_presets", "apply_preset_to_group"]

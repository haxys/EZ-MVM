"""Patterns: little reusable edits (1-4 bars) that auto-fill drops into gaps when "Varied layouts" is on.

Three places hold patterns, and a name found earlier wins:

1. the project file (`[[patterns]]`): its own patterns, and copies of library patterns it has used,
   so a project renders the same on any machine and later library edits don't change it;
2. your patterns library, shared by all projects (`library_path()`; `$EZMVM_PATTERNS` overrides it);
3. the built-ins that ship with EZ-MVM (`ezmvm/data/patterns.toml`).
"""

from __future__ import annotations

import os
import sys

from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING

import tomli_w

from .storage import project_from_dict, project_to_dict
from .storage.project_file import tomllib  # tomli on Python 3.10
from .choreography import Pattern, Project

if TYPE_CHECKING:  # pragma: no cover
    from .plugins import Registry
    from .timeline import Timeline

SOURCES = ("project", "library", "built-in")


@dataclass
class Available:
    pattern: Pattern
    source: str  # one of SOURCES


def _parse(data: dict) -> list[Pattern]:
    # Reuse the project parser so patterns read the same wherever they're stored.
    return project_from_dict({"patterns": data.get("patterns", [])}).patterns


def _dump(patterns: list[Pattern]) -> dict:
    return {"patterns": project_to_dict(Project(patterns=list(patterns))).get("patterns", [])}


def builtin_patterns() -> list[Pattern]:
    text = resources.files("ezmvm").joinpath("data/patterns.toml").read_text(encoding="utf-8")
    return _parse(tomllib.loads(text))


def library_path() -> Path:
    """Your patterns library: $EZMVM_PATTERNS, else patterns.toml in the platform's per-user config folder."""
    override = os.environ.get("EZMVM_PATTERNS")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "ezmvm" / "patterns.toml"


def load_library() -> list[Pattern]:
    path = library_path()
    if not path.exists():
        return []
    return _parse(tomllib.loads(path.read_text(encoding="utf-8")))


def save_library(patterns: list[Pattern]) -> Path:
    path = library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(tomli_w.dumps(_dump(patterns)).encode("utf-8"))
    return path


def available(project: Project) -> dict[str, Available]:
    """Every pattern the project can use, by name: the project's own, then the library, then built-ins."""
    out: dict[str, Available] = {}
    for source, pats in (("project", project.patterns), ("library", load_library()), ("built-in", builtin_patterns())):
        for p in pats:
            out.setdefault(p.name, Available(p, source))
    return out


def check(pattern: Pattern, registry: Registry) -> list[str]:
    """Problems that would stop auto-fill from using a pattern (empty if it's fine)."""
    problems = []
    if not pattern.steps:
        problems.append(f"Pattern '{pattern.name}' has no steps.")
    prev: list[str] = []
    seen: set[str] = set()
    for n, st in enumerate(pattern.steps, 1):
        try:
            slots = registry.get("layouts", st.layout).slots
        except Exception:
            problems.append(f"Pattern '{pattern.name}', step {n}: unknown layout '{st.layout}'.")
            continue
        if st.bars <= 0:
            problems.append(f"Pattern '{pattern.name}', step {n}: bars must be more than 0.")
        if len(st.roles) > len(slots):
            problems.append(f"Pattern '{pattern.name}', step {n}: {len(st.roles)} roles for a layout with "
                            f"{len(slots)} slot(s) ({', '.join(slots)}).")
        roles = [r for r in st.roles if r]
        if len(set(roles)) != len(roles):
            problems.append(f"Pattern '{pattern.name}', step {n}: a role can only fill one slot at a time.")
        back = [r for r in roles if r in seen and r not in prev]
        if back:
            problems.append(f"Pattern '{pattern.name}', step {n}: role(s) {', '.join(back)} come back after a "
                            "break; a clip can only carry over from the step right before.")
        seen |= set(roles)
        prev = roles
    return problems


def embed_used(project: Project, tl: Timeline) -> list[str]:
    """Copy library patterns the timeline uses into the project, so it keeps rendering the same. Returns
    the names copied."""
    used = {s.pattern for s in tl.shots if s.pattern}
    have = {p.name for p in project.patterns}
    lib = {p.name: p for p in load_library()}
    added = [name for name in sorted(used - have) if name in lib]
    project.patterns.extend(lib[name] for name in added)
    return added

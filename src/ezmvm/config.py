"""Compatibility module: the project model now lives in ezmvm.choreography and project files in ezmvm.storage.

New code should import from those packages. Names here stay importable for plugins and scripts.
"""

from .choreography.model import (  # noqa: F401
    AnimaticSettings,
    AudioSettings,
    BeatSettings,
    CREDITS_PLACEMENTS,
    Clip,
    ClipSyncSettings,
    CreditsSettings,
    EffectSpec,
    IMAGE_SUFFIXES,
    INTRO_BACKGROUND,
    INTRO_FADE,
    INTRO_SCALE,
    IntroSettings,
    OutputSettings,
    OverlaySpec,
    Pattern,
    PatternStep,
    Project,
    SectionSpec,
    SectionVariety,
    SequencerSettings,
    ShotSpec,
    SlotSpec,
    TransitionSettings,
    VARIETY_TOGGLES,
    VarietySettings,
    credits_background_image,
    effective_variety,
)
from .storage.project_file import (  # noqa: F401
    TEMPLATE,
    load_project,
    parse_project,
    project_from_dict,
    project_to_dict,
    save_project,
    tomllib,
)
from .app.labels import VARIETY_LABELS  # noqa: F401,E402  (UI text; moved out of the model)

"""Auto-fill context: generating the shots, transitions and footage the user didn't place by hand.

    planning.py          explicit shots, then a GapFiller for the rest (GridFill, VariedFill, PatternFill)
    cuts.py              cut times: every N beats, varied lengths, syncopation, swing
    pattern_fill.py      Variety "Varied layouts": multi-shot patterns that fit the footage
    section_patterns.py  section-level slot rules (pattern = "alternate" / "alternate_reverse")
    transitions.py       TransitionPicker and its PoolChoosers (cycle, random, per-section random)
    casting.py           explicit clips, placeholders and sequencer picks for every slot
    seeding.py           per-section, per-purpose seeded randomness
"""

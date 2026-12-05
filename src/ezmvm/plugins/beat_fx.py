"""Building blocks for beat-driven picture effects (pulse, pop, shake and third-party ones).

A beat effect usually needs two things: which beats it reacts to (`beat_times`, with the shared `on_param`
option), and an FFmpeg expression for "how strongly right now" built from one term per beat (`per_beat`).
Times are seconds from the shot's first frame, as in EffectContext.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from .base import EffectContext, Param

ON_CHOICES = ("beats", "major", "half")


def on_param(label: str = "On", default: str = "beats") -> Param:
    """The usual 'which beats' option: every beat, the first beat of each bar, or beats plus off-beats."""
    return Param("on", label, default, choices=ON_CHOICES,
                 help="beats: every beat. major: the first beat of each bar. half: every beat and the off-beats.")


def beat_times(ctx: EffectContext, on: str = "beats") -> list[float]:
    """The beats of the shot an effect reacts to (`on` is one of ON_CHOICES), rounded to 0.1 ms."""
    if on == "major":
        beats = list(ctx.strong)
    elif on == "half":
        b = list(ctx.beats)
        beats = sorted(b + [(x + y) / 2 for x, y in zip(b, b[1:])])
    elif on == "beats":
        beats = list(ctx.beats)
    else:
        raise ValueError(f"'on' must be one of {', '.join(ON_CHOICES)}")
    return [round(b, 4) for b in beats if 0 <= b < ctx.length]


def per_beat(times: Sequence[float], term: Callable[[float, float | None], str], combine: str = "max") -> str:
    """Combine one expression per beat into one FFmpeg expression.

    `term(beat, next_beat)` returns the expression for one beat (next_beat is None for the last one).
    combine="max": overlapping beats, the stronger wins (terms should be 0 away from their beat).
    combine="sum": terms add up (use it when each term is already gated to its own stretch, e.g. until
    the next beat, or when terms can be negative, like a shake's offset).
    Returns "0" for no beats.
    """
    if not times:
        return "0"
    nxt: list[float | None] = [*times[1:], None]
    terms = [term(b, n) for b, n in zip(times, nxt)]
    if combine == "sum":
        return "+".join(f"({t})" for t in terms)
    if combine != "max":
        raise ValueError("combine must be 'max' or 'sum'")
    expr = terms[0]
    for t in terms[1:]:
        expr = f"max({expr},{t})"
    return expr

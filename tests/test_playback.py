"""The play-start marker: Play always starts from where the user last clicked, not where it paused."""

from ezmvm.playback import PlayStart


def test_starts_at_zero():
    assert PlayStart().play_from(duration=60.0) == 0.0


def test_play_restarts_from_the_set_point_after_a_pause():
    cue = PlayStart()
    cue.set(12.5)
    assert cue.play_from(duration=60.0) == 12.5
    # Playback ran on and paused elsewhere: that does not move the start.
    assert cue.play_from(duration=60.0) == 12.5


def test_a_new_click_sets_a_new_start():
    cue = PlayStart()
    cue.set(12.5)
    cue.set(30.0)
    assert cue.at == 30.0


def test_negative_times_clamp_to_zero():
    cue = PlayStart()
    cue.set(-3.0)
    assert cue.at == 0.0


def test_a_start_at_or_past_the_end_plays_from_the_top():
    cue = PlayStart()
    cue.set(59.98)
    assert cue.play_from(duration=60.0) == 0.0
    cue.set(75.0)  # the song got shorter since it was set
    assert cue.play_from(duration=60.0) == 0.0


def test_reset_returns_to_the_top():
    cue = PlayStart()
    cue.set(20.0)
    cue.reset()
    assert cue.at == 0.0

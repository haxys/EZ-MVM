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


# ------------------------------------------------------------ arrow-key seeking
from ezmvm.playback import BAR, BEAT, EIGHTH, step_from  # noqa: E402

BEATS = [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5]   # 120 BPM from 1 s
DOWNS = [1.0, 3.0]                                  # 4/4 bars


def test_right_arrow_moves_to_the_next_beat():
    assert step_from(1.2, +1, BEAT, BEATS, DOWNS) == 1.5


def test_on_a_beat_the_arrow_moves_to_the_next_or_previous_one():
    assert step_from(2.0, +1, BEAT, BEATS, DOWNS) == 2.5
    assert step_from(2.0, -1, BEAT, BEATS, DOWNS) == 1.5


def test_left_arrow_moves_to_the_previous_beat():
    assert step_from(2.2, -1, BEAT, BEATS, DOWNS) == 2.0


def test_eighth_beat_steps():
    assert step_from(2.0, +1, EIGHTH, BEATS, DOWNS) == 2.0625
    assert step_from(2.0, -1, EIGHTH, BEATS, DOWNS) == 1.9375


def test_bar_steps_go_downbeat_to_downbeat():
    assert step_from(1.2, +1, BAR, BEATS, DOWNS) == 3.0
    assert step_from(3.0, -1, BAR, BEATS, DOWNS) == 1.0


def test_before_the_first_beat_left_goes_to_the_top():
    assert step_from(0.6, -1, BEAT, BEATS, DOWNS) == 0.0
    assert step_from(1.0, -1, BAR, BEATS, DOWNS) == 0.0


def test_past_the_last_stop_the_playhead_stays_put():
    assert step_from(4.5, +1, BEAT, BEATS, DOWNS) == 4.5
    assert step_from(3.2, +1, BAR, BEATS, DOWNS) == 3.2


def test_without_beats_only_the_top_is_a_stop():
    assert step_from(5.0, -1, BEAT, [], []) == 0.0
    assert step_from(5.0, +1, BEAT, [], []) == 5.0


def test_a_hair_off_a_beat_still_counts_as_on_it():
    # Float noise from the last step must not make the next press land on the same beat again.
    assert step_from(2.0 - 1e-6, +1, BEAT, BEATS, DOWNS) == 2.5

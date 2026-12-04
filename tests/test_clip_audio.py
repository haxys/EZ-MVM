"""A slot can play its clip's own sound mixed with the song (off by default)."""

from pathlib import Path

import numpy as np

from ezmvm.media import ProbeCatalog
from ezmvm.storage import project_from_dict, project_to_dict
from ezmvm.config import Clip, Project, SectionSpec, ShotSpec, SlotSpec
from ezmvm.media import decode_audio, probe
from ezmvm.plugins import default_registry
from ezmvm.render import clip_sounds, duck_intervals, preview_mix, render
from ezmvm.timeline import build_timeline, describe

REG = default_registry()
SR = 22050


def _project(media, slots_per_shot, transition="fade", duck=1.0):
    """Four 2-beat (1 s) shots at 120 BPM over the 8 s test song; sync off so in-points stay put."""
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.audio.fade_out = 0.0
    p.audio.duck = duck
    p.beats.min_shot = 0.25
    p.transitions.duration = 0.2
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=2, transition=transition, slots=slots) for slots in slots_per_shot])]
    return p


def _timeline(p):
    return build_timeline(p, np.arange(0, 8, 0.5), 8.0, REG, catalog=ProbeCatalog())


def _tone(samples, t0, t1, freq=1000.0):
    """Amplitude of `freq` in samples[t0:t1] (seconds), by correlation."""
    x = samples[int(t0 * SR):int(t1 * SR)]
    n = np.arange(len(x)) / SR
    return 2 * abs(np.dot(x, np.exp(-2j * np.pi * freq * n))) / max(1, len(x))


def test_slot_audio_round_trips_and_defaults_off(media):
    p = _project(media, [[SlotSpec(clip="talk.mp4", audio=True, volume=0.5)], [SlotSpec(clip="talk.mp4")]])
    q = project_from_dict(project_to_dict(p), base_dir=media)
    a, b = q.sections[0].shots[0].slots[0], q.sections[0].shots[1].slots[0]
    assert (a.audio, a.volume) == (True, 0.5)
    assert (b.audio, b.volume) == (None, None)
    tl = _timeline(q)
    assert tl.shots[0].slots[0].audio and tl.shots[0].slots[0].volume == 0.5
    assert not tl.shots[1].slots[0].audio and tl.shots[1].slots[0].volume == 1.0
    assert "+sound 50%" in describe(tl)
    q.audio.duck = 2
    assert any("duck" in x for x in q.validate(animatic=True))


def test_clip_sounds_skip_silent_clips_and_follow_transitions(media):
    p = _project(media, [[SlotSpec(clip="a.mp4", audio=True)],          # no audio stream
                         [SlotSpec(clip="talk.mp4", audio=True, start=1.0)],
                         [SlotSpec(clip="talk.mp4", audio=True, volume=0)],  # muted
                         [SlotSpec(clip="talk.mp4")]])
    tl = _timeline(p)
    sounds = clip_sounds(tl)
    assert len(sounds) == 1
    s, shot = sounds[0], tl.shots[1]
    assert s.at == shot.start and s.start == 1.0
    assert abs(s.length - shot.length) < 1e-9
    # Fades match the visual transitions in and out of the shot.
    assert abs(s.fade_in - tl.shots[0].transition_duration) < 1e-9
    assert abs(s.fade_out - shot.transition_duration) < 1e-9


def test_duck_intervals_merge_close_spans():
    class S:
        def __init__(self, at, length):
            self.at, self.length = at, length
    assert duck_intervals([S(3, 1), S(0, 1), S(1.2, 1)]) == [(0, 2.2), (3, 4)]


def test_mix_plays_clip_sound_only_in_its_shot(media, tmp_path):
    p = _project(media, [[], [SlotSpec(clip="talk.mp4", audio=True)], [], []], transition="cut")
    tl = _timeline(p)
    shot = tl.shots[1]
    mix = decode_audio(preview_mix(p, tl, tmp_path / "mix.wav"), SR)
    assert abs(len(mix) / SR - 8.0) < 0.05
    inside = _tone(mix, shot.start + 0.05, shot.end - 0.05)
    assert inside > 0.1  # the test tone is at 0.125
    assert _tone(mix, 0.0, shot.start - 0.05) < 0.02
    assert _tone(mix, shot.end + 0.05, 8.0) < 0.02


def test_speed_change_keeps_clip_sound_in_sync(media, tmp_path):
    p = _project(media, [[], [SlotSpec(clip="talk.mp4", audio=True)], [], []], transition="cut")
    tl = _timeline(p)
    tl.shots[1].slots[0].rate = 1.1  # as beat sync would set it: 10% faster
    shot = tl.shots[1]
    mix = decode_audio(preview_mix(p, tl, tmp_path / "fast.wav"), SR)
    # Pitch is kept (atempo, not resampling) and the sound stops exactly at the cut.
    assert _tone(mix, shot.start + 0.05, shot.end - 0.05) > 0.1  # the test tone is at 0.125
    assert _tone(mix, shot.start + 0.05, shot.end - 0.05, freq=1100) < 0.05
    assert _tone(mix, shot.end + 0.05, 8.0) < 0.02


def test_ducking_lowers_the_music_under_clip_sound(media, tmp_path):
    def kick_level(duck):
        p = _project(media, [[], [], [SlotSpec(clip="talk.mp4", audio=True)], []], duck=duck)
        tl = _timeline(p)
        mix = decode_audio(preview_mix(p, tl, tmp_path / f"duck{duck}.wav"), SR)
        shot = tl.shots[2]
        return _tone(mix, shot.start + 0.3, shot.end - 0.1, freq=60), _tone(mix, 0.0, 1.0, freq=60)

    under, before = kick_level(0.25)
    plain, plain_before = kick_level(1.0)
    assert under < 0.4 * plain
    assert abs(before - plain_before) / plain_before < 0.05  # music is untouched away from the clip


def test_render_with_clip_sound(media, tmp_path):
    p = _project(media, [[SlotSpec(clip="talk.mp4", audio=True)], [SlotSpec(clip="a.mp4", audio=True)],
                         [SlotSpec(clip="b.mp4")], [SlotSpec(clip="talk.mp4", audio=True, start=2.0)]], duck=0.5)
    p.clips = [Clip("talk.mp4")]
    p.output.path = str(tmp_path / "out.mp4")
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.output.preset = "ultrafast"
    info = probe(render(p))
    assert info.has_audio and abs(info.duration - 8.0) < 0.15
    mix = decode_audio(info.path, SR)
    assert _tone(mix, 0.1, 0.9) > 0.1 and _tone(mix, 1.3, 1.9) < 0.02


def test_preview_audio_plays_the_song_until_a_slot_wants_clip_sound(media):
    from contextlib import contextmanager

    from ezmvm.app import PreviewAudio

    mixed, busy = [], []

    def mix(project, tl, out):
        mixed.append(out)
        out.write_bytes(b"")

    @contextmanager
    def wait():
        busy.append(True)
        yield

    preview = PreviewAudio(mix)
    song = str(media / "song.wav")
    quiet = _project(media, [[SlotSpec(clip="talk.mp4")], [], [], []])
    quiet.audio.start = 0.5
    assert preview.source(song, quiet, lambda: 1 / 0) == (song, 0.5)  # no slot asks: nothing resolved
    no_sound = _project(media, [[SlotSpec(clip="a.mp4", audio=True)], [], [], []])
    assert preview.source(song, no_sound, lambda: _timeline(no_sound)) == (song, 0.0)  # the clip has none

    loud = _project(media, [[SlotSpec(clip="talk.mp4", audio=True)], [], [], []])
    path, offset = preview.source(song, loud, lambda: _timeline(loud), busy=wait)
    assert offset == 0.0 and Path(path).name.startswith("preview_") and len(mixed) == len(busy) == 1
    assert preview.source(song, loud, lambda: _timeline(loud), busy=wait)[0] == path and len(mixed) == 1  # cached
    loud.audio.duck = 0.5
    other, _ = preview.source(song, loud, lambda: _timeline(loud))
    assert other != path and not Path(path).exists() and len(mixed) == 2  # one mix kept at a time

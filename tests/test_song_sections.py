"""Auto sections: per-bar features -> novelty boundaries on phrases -> repeat letters and energy levels."""

import wave

import numpy as np
import pytest

from ezmvm import edit
from ezmvm.app import suggestion_rows
from ezmvm.choreography import Project, SectionSpec, ShotSpec
from ezmvm.cli import build_parser, main
from ezmvm.song import SectionOptions, SuggestedSection, suggest_sections
from ezmvm.song.sections import downbeat_phase, novelty, phrase_origin, _frame_features
from ezmvm.storage import load_project, parse_project, project_to_dict, save_project

SR = 22050
BEAT = 0.5  # 120 BPM: a bar of 4/4 is 2 s
CHORDS = {"C": [261.6, 329.6, 392.0], "Am": [220, 261.6, 329.6], "F": [174.6, 220, 261.6],
          "G": [196, 246.9, 293.7], "Dm": [146.8, 174.6, 220], "E": [164.8, 207.7, 246.9]}


def _tone(freqs, dur, amp, saw=False):
    t = np.arange(int(dur * SR)) / SR
    wave_ = sum((2 * ((f * t) % 1) - 1) if saw else np.sin(2 * np.pi * f * t) for f in freqs)
    return amp * wave_ * np.minimum(1, t / 0.01) * np.exp(-t * 1.5)


def _kick(amp):
    t = np.arange(int(0.2 * SR)) / SR
    return amp * np.sin(2 * np.pi * (50 + 80 * np.exp(-t * 30)) * t) * np.exp(-t * 20)


def _hit(dur, amp, rng):
    t = np.arange(int(dur * SR)) / SR
    return amp * rng.standard_normal(len(t)) * np.exp(-t * 40)


def _part(kind, bars, rng):
    """A: quiet sine chords (C, Am), a soft kick on the one. B: loud saw chords (F, G), kick on every beat,
    snare, hats. C: saw chords (Dm, E), strong one, light hats: in between."""
    out = np.zeros(int(bars * 4 * BEAT * SR) + SR)

    def put(i, x):
        out[i:i + len(x)] += x
    for b in range(bars):
        for k in range(4):
            i = int((b * 4 + k) * BEAT * SR)
            if kind == "A" and k == 0:
                put(i, _tone(CHORDS["C" if b % 2 == 0 else "Am"], 4 * BEAT, 0.05))
                put(i, _kick(0.15))
            elif kind == "B":
                if k % 2 == 0:
                    put(i, _tone(CHORDS["F" if b % 2 == 0 else "G"], 2 * BEAT, 0.08, saw=True))
                put(i, _kick(0.5 if k == 0 else 0.35))
                if k % 2:
                    put(i, _hit(0.15, 0.25, rng))
                put(i, _hit(0.05, 0.08, rng))
                put(i + int(BEAT / 2 * SR), _hit(0.05, 0.08, rng))
            elif kind == "C":
                if k == 0:
                    put(i, _tone(CHORDS["Dm" if b % 2 == 0 else "E"], 4 * BEAT, 0.07, saw=True))
                put(i, _kick(0.4 if k == 0 else 0.1))
                put(i, _hit(0.05, 0.12, rng))
    return out[:int(bars * 4 * BEAT * SR)]


def song(structure="ABABC", bars=8, pickup=0):
    """Samples and beat times of a made-up song; `pickup` beats of silence come before the first downbeat."""
    rng = np.random.default_rng(0)
    y = np.concatenate([np.zeros(int(pickup * BEAT * SR))] + [_part(k, bars, rng) for k in structure])
    return y.astype(np.float32), np.arange(0, len(y) / SR - 1e-6, BEAT)


def write_wav(path, y):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
    return path


# ---------------------------------------------------------------- the analysis
def test_finds_the_changes_the_repeats_and_the_energy():
    y, beats = song("ABABC")
    found = suggest_sections(y, SR, beats)
    assert [s.first_bar for s in found] == [0, 8, 16, 24, 32]
    assert [s.bars for s in found] == [8] * 5
    assert [s.group for s in found] == ["A", "B", "A", "B", "C"]
    assert [s.energy for s in found] == ["low", "high", "low", "high", "mid"]
    assert [s.name for s in found] == ["A1 · low", "B1 · high", "A2 · low", "B2 · high", "C1 · mid"]
    assert [s.start for s in found] == [0.0, 16.0, 32.0, 48.0, 64.0]
    assert found[-1].end == pytest.approx(80.0)
    assert min(s.energy_score for s in found) == 0 and max(s.energy_score for s in found) == 1


def test_a_repeated_part_stays_one_section_and_letters_follow_first_appearance():
    y, beats = song("AABCB")
    found = suggest_sections(y, SR, beats)
    assert [(s.first_bar, s.bars, s.group) for s in found] == [(0, 16, "A"), (16, 8, "B"), (24, 8, "C"),
                                                              (32, 8, "B")]
    assert [s.repeat for s in found] == [1, 1, 1, 2]


def test_a_pickup_gets_a_lead_in_so_bars_count_from_the_downbeat():
    y, beats = song("ABAB", pickup=1)
    found = suggest_sections(y, SR, beats)
    assert found[0].group is None and found[0].name == "Lead-in"
    assert found[0].start == 0 and found[0].end == pytest.approx(0.5)
    assert [s.start for s in found[1:]] == pytest.approx([0.5, 16.5, 32.5, 48.5])
    assert [s.group for s in found[1:]] == ["A", "B", "A", "B"]


def test_downbeat_phase_follows_the_low_end_and_chord_changes():
    y, beats = song("AB", pickup=3)
    times, _loud, _cent, _flux, kick, _bands, chroma = _frame_features(y, SR)
    assert downbeat_phase(beats, times, kick, chroma, 4) == 3
    assert downbeat_phase(beats, times, kick, chroma, 1) == 0


def test_eight_bar_phrases_and_minimum_length():
    y, beats = song("ABABC", bars=8)
    eight = suggest_sections(y, SR, beats, options=SectionOptions(phrase=8))
    assert [s.first_bar for s in eight] == [0, 8, 16, 24, 32]
    long = suggest_sections(y, SR, beats, options=SectionOptions(min_bars=16))
    assert all(s.bars >= 16 for s in long)


def test_a_short_or_uniform_song_is_one_section():
    y, beats = song("A", bars=6)
    found = suggest_sections(y, SR, beats)
    assert len(found) == 1 and found[0].group == "A" and found[0].energy == "mid"
    with pytest.raises(ValueError, match="too short"):
        suggest_sections(y[:SR], SR, beats[:2])


def test_options_are_checked():
    y, beats = song("AB")
    for bad in (SectionOptions(phrase=3), SectionOptions(min_bars=0), SectionOptions(sensitivity=2)):
        with pytest.raises(ValueError):
            suggest_sections(y, SR, beats, options=bad)


def test_novelty_peaks_where_the_music_changes_and_phrases_find_their_origin():
    ssm = np.zeros((12, 12))
    ssm[:6, :6] = ssm[6:, 6:] = 1
    nov = novelty(ssm, half=2)
    assert int(np.argmax(nov)) == 6 and nov[6] == 1 and nov[0] == 0
    curve = np.zeros(21)
    curve[[2, 6, 10, 14, 18]] = 1
    assert phrase_origin(curve, 4) == 2


# ---------------------------------------------------------------- applying them
def _suggestions():
    return [SuggestedSection(0.0, 0.5, -1, 0, None, "low", 0.0),
            SuggestedSection(0.5, 16.5, 0, 8, "A", "low", 0.0, 1),
            SuggestedSection(16.5, 32.5, 8, 8, "B", "high", 1.0, 1),
            SuggestedSection(32.5, 48.5, 16, 8, "A", "low", 0.1, 2)]


def test_applying_replaces_sections_keeps_their_settings_and_colors_repeats_alike():
    p = Project()
    p.sections = [SectionSpec("Verse", 0.0, layout="triptych", every=2, time_signature="3/4",
                              shots=[ShotSpec(beats=2)]),
                  SectionSpec("Drop", 20.0, layout="split_mirror", transitions=["fade"])]
    assert edit.pinned_shot_count(p) == 1
    assert edit.apply_section_suggestions(p, _suggestions()) == 1
    assert [s.name for s in p.sections] == ["Lead-in", "A1 · low", "B1 · high", "A2 · low"]
    assert [s.start for s in p.sections] == [0.0, 0.5, 16.5, 32.5]
    assert [s.group for s in p.sections] == [None, "A", "B", "A"]
    assert [s.energy for s in p.sections] == [None, "low", "high", "low"]
    assert [s.layout for s in p.sections] == ["triptych", "triptych", "triptych", "split_mirror"]
    assert p.sections[1].every == 2 and p.sections[1].time_signature == "3/4"
    assert p.sections[3].transitions == ["fade"] and p.sections[3].transitions is not p.sections[1].transitions
    assert all(not s.shots for s in p.sections)
    assert p.sections[1].color == p.sections[3].color != p.sections[2].color
    with pytest.raises(ValueError):
        edit.apply_section_suggestions(p, [])


def test_group_and_energy_round_trip_and_are_checked(tmp_path):
    p = Project()
    edit.apply_section_suggestions(p, _suggestions())
    back = parse_project(__import__("tomli_w").dumps(project_to_dict(p)))
    assert [(s.group, s.energy) for s in back.sections] == [(s.group, s.energy) for s in p.sections]
    assert "group" not in project_to_dict(Project(sections=[SectionSpec("x", 0.0)]))["sections"][0]
    p.sections[1].energy = "extreme"
    assert any("energy" in msg for msg in p.validate(animatic=True))


def test_rows_for_the_front_ends():
    rows = suggestion_rows(_suggestions())
    assert rows[0] == ("0:00", "0.5 s", "Lead-in", "—", "—")
    assert rows[1] == ("0:00.5", "8 bars", "A1 · low", "A (1 of 2)", "low ▮")
    assert rows[2][3:] == ("B (once)", "high ▮▮▮")


# ---------------------------------------------------------------- CLI
@pytest.fixture(scope="module")
def song_project(tmp_path_factory):
    d = tmp_path_factory.mktemp("sections")
    y, _ = song("ABABC")
    write_wav(d / "song.wav", y)
    p = Project(base_dir=d)
    p.audio.path = "song.wav"
    p.beats.detector, p.beats.options = "fixed", {"bpm": 120}
    p.sections = [SectionSpec("Song", 0.0, layout="triptych", shots=[ShotSpec(beats=4)])]
    save_project(p, d / "p.toml")
    return d / "p.toml"


def test_cli_defaults_match_the_analysis():
    args = build_parser().parse_args(["sections", "p.toml"])
    d = SectionOptions()
    assert (args.phrase, args.min_bars, args.sensitivity, args.similarity) == \
        (d.phrase, d.min_bars, d.sensitivity, d.similarity)


def test_cli_prints_suggestions_and_applies_them(song_project, capsys):
    before = song_project.read_text()
    assert main(["sections", str(song_project)]) == 0
    out = capsys.readouterr().out
    assert "B2 · high" in out and "C (once)" in out and "--apply" in out
    assert song_project.read_text() == before
    assert main(["sections", str(song_project), "--apply"]) == 1  # would drop the pinned shot
    assert "--force" in capsys.readouterr().err
    assert main(["sections", str(song_project), "--apply", "--force"]) == 0
    p = load_project(song_project)
    assert [s.group for s in p.sections] == ["A", "B", "A", "B", "C"]
    assert [s.start for s in p.sections] == pytest.approx([0, 16, 32, 48, 64], abs=0.05)
    assert all(s.layout == "triptych" for s in p.sections)

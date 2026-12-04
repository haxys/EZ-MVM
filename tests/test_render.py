from ezmvm.config import Clip, CreditsSettings, IntroSettings, OverlaySpec, Project
from ezmvm.media import probe
from ezmvm.render import render


def test_end_to_end_render(media, tmp_path):
    p = Project(base_dir=media, clips=[Clip("a.mp4"), Clip("b.mp4", start=0.5)])
    p.audio.path = "song.wav"
    p.output.path = str(tmp_path / "out.mp4")
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.output.preset = "ultrafast"
    p.beats.every = 2
    p.transitions.pool = ["fade", "cut", "wipeleft"]
    p.intro = IntroSettings("intro.mp4")
    p.overlays = [OverlaySpec("watermark", {"path": "logo.png"})]
    p.credits = CreditsSettings(lines=["Song: test", "Edited by: pytest"], duration=1.5, fontsize=16)

    out = render(p)
    info = probe(out)
    assert info.has_video and info.has_audio
    assert (info.width, info.height) == (320, 180)
    assert abs(info.duration - (1 + 8 + 1.5)) < 0.15


def test_animatic_needs_only_the_song(media, tmp_path):
    from ezmvm.config import SectionSpec, ShotSpec, SlotSpec
    from ezmvm.render import render_animatic

    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.output.path = str(tmp_path / "final.mp4")
    p.intro = IntroSettings("missing_intro.mp4", duration=1.0)
    p.overlays = [OverlaySpec("watermark", {"path": "missing_logo.png"})]
    p.credits = CreditsSettings(lines=["Credits"], duration=1.0)
    p.sections = [SectionSpec("Verse", 0.0, bpm=120, shots=[ShotSpec(beats=4, layout="triptych",
                                                                       slots=[SlotSpec(clip="nope.mp4")])]),
                  SectionSpec("Chorus", 4.0, layout="triptych_mirror", every=2)]
    out = render_animatic(p)
    assert out.name == "final_animatic.mp4"
    info = probe(out)
    assert (info.width, info.height) == (640, 360)
    assert abs(info.duration - (1 + 8 + 1)) < 0.15


def test_layout_transitions_render(media, tmp_path):
    from ezmvm.config import SectionSpec, ShotSpec
    from ezmvm.render import render_animatic

    names = ["columns_in", "center_expand", "center_collapse", "column_cascade", "columns_out"]
    layouts = ["single", "triptych", "single", "triptych_mirror", "triptych", "single"]
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.audio.end = 6.0
    p.animatic.path = str(tmp_path / "lt.mp4")
    p.beats.min_shot = 0.25
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=2, layout=lay, transition=names[i] if i < len(names) else None, transition_duration=0.4)
        for i, lay in enumerate(layouts)])]
    info = probe(render_animatic(p))
    assert abs(info.duration - 6.0) < 0.1  # the split/concat transitions keep the timing exact


def test_shots_join_in_segments_with_exact_timing(media, tmp_path, monkeypatch):
    """Long edits are joined a few shots per FFmpeg run; transitions across segment seams still work."""
    from ezmvm.config import SectionSpec
    from ezmvm.render import Renderer, render_animatic

    monkeypatch.setattr(Renderer, "SEGMENT_SHOTS", 3)
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.animatic.path = str(tmp_path / "seg.mp4")
    p.beats.min_shot = 0.25
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, every=1, layout="triptych",
                              transitions=["fade", "cut", "panel_slide", "wipeleft"]),
                  SectionSpec("B", 4.0, bpm=120, first_beat=0.0, every=2, transitions=["fade", "cut"])]
    r = Renderer(p, animatic=True)
    assert len(r.segments(r.timeline())) > 3
    info = probe(render_animatic(p))
    assert abs(info.duration - 8.0) < 0.05



def test_sound_runs_the_whole_length_across_joined_segments(media, tmp_path, monkeypatch):
    """Picture and sound are rendered apart, then muxed: the sound must not stop at a segment seam."""
    import subprocess

    from ezmvm.config import SectionSpec
    from ezmvm.media import ffmpeg_exe
    from ezmvm.render import Renderer, render_animatic

    monkeypatch.setattr(Renderer, "SEGMENT_SHOTS", 2)
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.animatic.path = str(tmp_path / "av.mp4")
    p.credits = CreditsSettings(lines=["Credits"], duration=1.0)
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, every=2, transitions=["fade", "cut"])]
    out = render_animatic(p)
    info = probe(out)
    assert abs(info.duration - 9.0) < 0.1
    packets = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(out), "-map", "0:a", "-c", "copy", "-f",
                              "framecrc", "-"], capture_output=True, text=True, check=True).stdout
    rows = [line.split(",") for line in packets.splitlines() if line and not line.startswith("#")]
    assert all(int(r[3]) >= 1000 for r in rows[:-1])  # every AAC packet advances time (no stalled timestamps)
    assert int(rows[-1][2]) / 48000 > 8.9  # the sound reaches the end of the credits


def test_output_never_carries_a_rotation_tag(media, tmp_path, monkeypatch):
    """A rotation tag that reaches the encoded picture (some FFmpeg builds pass a phone clip's display
    matrix through) must not reach the video, or players show it on its side."""
    import ezmvm.render as r
    from conftest import make

    real = r.run_ffmpeg

    def tagging(args, **kw):
        real(args, **kw)
        out = args[-1]
        if out == "picture.mp4":  # stand in for such a build: tag the picture as rotated
            cwd = kw["cwd"]
            make(cwd / "tagged.mp4", "-display_rotation", "90", "-i", str(cwd / out), "-c", "copy")
            (cwd / "tagged.mp4").replace(cwd / out)
            assert probe(cwd / out).rotation in (90, -90, 270)

    monkeypatch.setattr(r, "run_ffmpeg", tagging)
    p = Project(base_dir=media, clips=[Clip("wide_rot.mp4"), Clip("a.mp4")])
    p.audio.path = "song.wav"
    p.output.path = str(tmp_path / "out.mp4")
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.output.preset = "ultrafast"
    info = probe(render(p))
    assert info.rotation == 0 and (info.width, info.height) == (320, 180)


def test_segments_with_different_colour_tags_keep_every_frame(media, tmp_path, monkeypatch):
    """Clips carry different colour tags (b.mp4 is tagged bt470bg, a.mp4 is untagged), and so do the joined
    segments made from them. FFmpeg rebuilds the final pass's filters when the tags change at a segment seam,
    which restarted the frame-count timestamps there: the frames after it were dropped and the render came out
    short (or, before the frame check, froze on the last shot)."""
    from ezmvm.config import SectionSpec, ShotSpec, SlotSpec
    from ezmvm.render import Renderer

    monkeypatch.setattr(Renderer, "SEGMENT_SHOTS", 1)  # every shot is its own segment, so every cut is a seam
    p = Project(base_dir=media)
    p.audio.path = "song.wav"
    p.audio.end = 4.0
    p.output.path = str(tmp_path / "out.mp4")
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.output.preset = "ultrafast"
    p.sections = [SectionSpec("A", 0.0, bpm=120, first_beat=0.0, shots=[
        ShotSpec(beats=2, transition="cut", slots=[SlotSpec(clip=c)]) for c in ("a.mp4", "b.mp4", "a.mp4", "b.mp4")])]
    info = probe(render(p))
    assert abs(info.duration - 4.0) < 0.1

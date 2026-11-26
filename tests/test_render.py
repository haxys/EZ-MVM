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

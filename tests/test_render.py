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

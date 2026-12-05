"""Logo opener (a still-image intro) and transparent watermarks, from PNG and SVG."""

import subprocess

import numpy as np
import pytest

from ezmvm.config import Clip, IntroSettings, OverlaySpec, Project
from ezmvm.media import ffmpeg_exe, probe, raster_image
from ezmvm.render import Renderer, render

from conftest import make

# A red disc on a transparent square: the corners must show whatever is behind it.
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100">'
       '<circle cx="50" cy="50" r="40" fill="#ff0000"/></svg>')


@pytest.fixture(scope="module")
def art(tmp_path_factory):
    d = tmp_path_factory.mktemp("art")
    (d / "logo.svg").write_text(SVG)
    # 40x20 watermark: left half opaque blue, right half fully transparent.
    make(d / "half.png", "-f", "lavfi", "-i", "color=c=blue:s=40x20,format=rgba,geq=r=0:g=0:b=255:a='if(lt(X,20),255,0)'",
         "-frames:v", "1")
    make(d / "green.mp4", "-f", "lavfi", "-i", "color=c=0x00ff00:s=320x180:r=24:d=6")
    make(d / "song.wav", "-f", "lavfi", "-i", "sine=frequency=60:sample_rate=22050:d=4")
    return d


def frame(path, t, w=320, h=180):
    raw = subprocess.run([ffmpeg_exe(), "-v", "error", "-ss", f"{t}", "-i", str(path), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3).astype(int)


def test_svg_is_drawn_sharp_at_the_size_asked_with_transparency(art):
    png = raster_image(art / "logo.svg", 400)
    assert png.suffix == ".png"
    info = probe(png)
    assert (info.width, info.height) == (400, 400)
    assert raster_image(art / "logo.svg", 400) == png  # drawn once, then reused
    raw = subprocess.run([ffmpeg_exe(), "-v", "error", "-i", str(png), "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
                         check=True, capture_output=True).stdout
    px = np.frombuffer(raw, np.uint8).reshape(400, 400, 4)
    assert px[0, 0, 3] == 0 and px[200, 200, 3] == 255
    assert raster_image(art / "half.png", 400) == art / "half.png"  # other images are read as they are


def test_intro_kind_follows_the_file():
    assert IntroSettings("logo.SVG").is_image and IntroSettings("logo.png").is_image
    assert not IntroSettings("intro.mp4").is_image
    assert IntroSettings("logo.png", duration=1.0, fade=2.0).fade_seconds == 0.5  # never more than half


def test_logo_opener_fades_and_watermark_keeps_transparency(art, tmp_path):
    p = Project(base_dir=art, clips=[Clip("green.mp4")])
    p.audio.path = "song.wav"
    p.output.path = str(tmp_path / "out.mp4")
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.output.preset = "ultrafast"
    p.transitions.pool = ["cut"]
    p.intro = IntroSettings("logo.svg", duration=2.0, fade=0.5)
    p.overlays = [OverlaySpec("watermark", {"path": "half.png", "position": "top-left", "opacity": 1.0,
                                            "scale": 0.125, "margin": 0})]
    info = probe(render(p))
    assert abs(info.duration - (2 + 4)) < 0.15

    start = frame(tmp_path / "out.mp4", 0.0)
    assert start.max() < 20  # fades in from black
    held = frame(tmp_path / "out.mp4", 1.0)
    r, g, b = held[90, 160]
    assert r > 200 and g < 60 and b < 60  # logo centred: 90 px disc inside a 160x90 box
    assert held[50, 120].max() < 30  # the SVG's transparent corner shows the black background
    assert frame(tmp_path / "out.mp4", 1.93).max() < 60  # fading back to black (last frames before the video)

    main = frame(tmp_path / "out.mp4", 3.5)
    r, g, b = main[10, 6]
    assert b > 200 and g < 60  # opaque half of the watermark
    r, g, b = main[10, 32]
    assert g > 200 and b < 60  # transparent half: the footage shows through
    assert main[100, 200][1] > 200  # no watermark outside its corner


def test_logo_opener_plan_uses_background_and_scale(art, tmp_path):
    p = Project(base_dir=art, clips=[Clip("green.mp4")])
    p.audio.path = "song.wav"
    p.output.width, p.output.height, p.output.fps = 320, 180, 24
    p.intro = IntroSettings("logo.svg", duration=3.0, scale=0.25, background="#202020")
    r = Renderer(p)
    plan = r.final_plan(r.timeline(), "main.mp4", tmp_path / "out.mp4")
    graph = plan.picture.files["graph.txt"]
    assert "color=c=#202020:s=320x180" in graph
    assert "scale=w=80:h=44:force_original_aspect_ratio=decrease" in graph
    assert "fade=t=in:st=0:d=1.000" in graph and "fade=t=out:st=2.000:d=1.000" in graph
    assert plan.picture.duration == pytest.approx(3.0 + 4.0)

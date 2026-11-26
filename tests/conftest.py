import subprocess

import pytest

from ezmvm.media import ffmpeg_exe


def make(path, *lavfi_args):
    subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *lavfi_args, str(path)], check=True)
    return path


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    click = "0.8*sin(2*PI*60*t)*exp(-30*mod(t,0.5))"  # a kick every 0.5 s = 120 BPM
    make(d / "song.wav", "-f", "lavfi", "-i", f"aevalsrc='{click}':s=22050:d=8")
    make(d / "a.mp4", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=5")
    make(d / "b.mp4", "-f", "lavfi", "-i", "smptebars=s=200x200:r=30:d=3")
    make(d / "tall.mp4", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=25:d=5")  # vertical (phone) clip
    make(d / "wide_rot.mp4", "-display_rotation", "90", "-i", str(d / "a.mp4"), "-c", "copy")  # stored sideways
    make(d / "intro.mp4", "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=24:d=1")
    make(d / "logo.png", "-f", "lavfi", "-i", "color=c=yellow:s=64x32", "-frames:v", "1")
    return d

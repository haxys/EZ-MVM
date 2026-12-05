import os
import subprocess
import tempfile

# Keep test runs out of the real per-user cache.
os.environ.setdefault("EZMVM_CACHE_DIR", tempfile.mkdtemp(prefix="ezmvm-test-cache-"))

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
    # A box that reverses direction every 0.5 s: visual beats (impacts) at 0.5, 1.0, 1.5, ...
    make(d / "bounce.mp4", "-f", "lavfi", "-i",
         "color=c=gray:s=320x180:r=30:d=4[bg];color=c=white:s=40x40:r=30:d=4[box];"
         "[bg][box]overlay=x='20+240*abs(mod(t\\,1)-0.5)':y=70")
    # A clip with its own sound: a steady 1 kHz tone (the song is a 60 Hz kick), so a mix can be measured.
    make(d / "talk.mp4", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=6", "-f", "lavfi", "-i",
         "sine=frequency=1000:sample_rate=48000:d=6", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
         "-shortest")
    make(d / "logo.png", "-f", "lavfi", "-i", "color=c=yellow:s=64x32", "-frames:v", "1")
    return d


@pytest.fixture(scope="session", autouse=True)
def _no_unsaved_changes_prompt():
    """GUI tests: closing or replacing an edited project answers Discard instead of blocking on a dialog
    (for the whole session, as some windows are closed when their module finishes)."""
    import sys

    if "PySide6" in sys.modules:
        from PySide6.QtWidgets import QMessageBox

        from ezmvm.gui.app import MainWindow
        MainWindow._ask_unsaved = lambda self: QMessageBox.StandardButton.Discard  # type: ignore[method-assign]
    yield


def pytest_addoption(parser):
    parser.addoption("--update-goldens", action="store_true", default=False,
                     help="Rewrite tests/goldens/*/ expected files from the current behaviour.")


@pytest.fixture
def golden(request):
    """Compare text to tests/goldens/<kind>/<name>; with --update-goldens, (re)write it instead."""
    from pathlib import Path

    update = request.config.getoption("--update-goldens")
    root = Path(__file__).parent / "goldens"

    def check(kind: str, name: str, text: str) -> None:
        path = root / kind / name
        if update or not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            if not update:
                pytest.fail(f"Golden {kind}/{name} was missing and has been written; check it in and re-run.")
            return
        expected = path.read_text(encoding="utf-8")
        assert text == expected, (f"{kind}/{name} differs from its golden. If the change is intended, run "
                                  f"pytest --update-goldens and review the diff.")
    return check

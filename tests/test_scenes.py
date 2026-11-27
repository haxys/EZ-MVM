import csv

import numpy as np
import pytest
from conftest import make

from ezmvm.cli import main
from ezmvm.media import probe
from ezmvm.plugins import default_registry
from ezmvm.scenes import SplitOptions, batch_split, check_folders, detect_cuts, find_videos

FPS = 25


def detector(name="adaptive", **kw):
    return default_registry().create("scene_detectors", name, **kw)


def textured(seed, h=72, w=128):
    return np.random.default_rng(seed).integers(0, 256, (h, w, 3), dtype=np.uint8)


def frames(*shots):
    """shots: (n_frames, frame_fn(i)) pairs -> list of (t, frame)."""
    out, i = [], 0
    for n, fn in shots:
        for k in range(n):
            out.append((i / FPS, fn(k)))
            i += 1
    return out


def big_scene(seed):
    # Smooth, wide image to pan across, so neighbouring frames are similar but never identical.
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 256, (12, 40, 3)).astype(np.float32)
    return np.kron(base, np.ones((24, 24, 1))).astype(np.uint8)  # 288 x 960


def pan(seed, speed=6):
    img = big_scene(seed)
    return lambda k: np.ascontiguousarray(img[50:122, k * speed:k * speed + 128])


def test_hard_cuts_found_and_pans_ignored():
    det = detector()
    cuts = det.detect(frames((50, pan(1)), (50, pan(2)), (50, pan(3))))
    assert cuts == pytest.approx([2.0, 4.0])


def test_cut_between_shots_with_identical_colors():
    # Same pixels, mirrored: the histogram cannot see this cut, the pixel term can.
    a = pan(4, speed=2)
    cuts = detector().detect(frames((40, a), (40, lambda k: a(k + 40)[:, ::-1])))
    assert cuts == pytest.approx([40 / FPS])


def test_flash_is_not_a_cut():
    a = pan(5, speed=2)
    white = np.full((72, 128, 3), 255, np.uint8)
    seq = frames((30, a), (2, lambda k: white), (30, lambda k: a(32 + k)))
    assert detector().detect(seq) == []
    assert detector("threshold").detect(seq) != []  # the naive approach splits at the flash


def test_min_length_merges_short_scenes():
    seq = frames((30, pan(6)), (5, pan(7)), (30, pan(8)))
    assert detector(min_length=0.5).detect(seq) == pytest.approx([30 / FPS])  # B merges into C
    assert len(detector(min_length=0.1).detect(seq)) == 2


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    d = tmp_path_factory.mktemp("lib")
    make(d / "three.mp4", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=2", "-f", "lavfi", "-i",
         "smptebars=s=160x90:r=25:d=1.6", "-f", "lavfi", "-i", "mandelbrot=s=160x90:r=25", "-f", "lavfi",
         "-i", "sine=d=5", "-filter_complex",
         "[2:v]trim=duration=1.4,setpts=PTS-STARTPTS[m];[0:v][1:v][m]concat=n=3:v=1:a=0,format=yuv420p[v]",
         "-map", "[v]", "-map", "3:a", "-shortest")
    (d / "sub").mkdir()
    make(d / "sub" / "one.mp4", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=1.5")
    (d / "readme.txt").write_text("not a video")
    return d


def test_detect_cuts_on_real_video(library):
    cuts, duration = detect_cuts(library / "three.mp4", detector())
    assert cuts == pytest.approx([2.0, 3.6], abs=0.05)
    assert duration == pytest.approx(5.0, abs=0.1)


def test_refuses_same_folder(library):
    with pytest.raises(ValueError, match="different"):
        check_folders(library, library / "." )
    assert main(["split", str(library), str(library)]) == 1


def test_batch_split_accurate(library, tmp_path):
    out = tmp_path / "clips"
    results = batch_split(library, out, SplitOptions(recursive=True))
    by_name = {r.source.name: r for r in results}
    assert set(by_name) == {"three.mp4", "one.mp4"}
    three = by_name["three.mp4"]
    assert [p.name for p in three.clips] == ["three_scene001.mp4", "three_scene002.mp4", "three_scene003.mp4"]
    lengths = [probe(p).duration for p in three.clips]
    assert lengths == pytest.approx([2.0, 1.6, 1.4], abs=0.08)
    assert all(probe(p).has_audio for p in three.clips)
    assert (out / "sub" / "one_scene001.mp4").exists()  # no cuts: the whole video is one clip
    rows = list(csv.DictReader((out / "scenes.csv").open()))
    assert [r["start"] for r in rows if r["clip"].startswith("three")] == ["0.000", "2.000", "3.600"]

    # Each clip is a single scene: splitting the output again finds nothing new.
    again = batch_split(out, tmp_path / "again", SplitOptions(recursive=True, dry_run=True))
    assert all(r.cuts == [] for r in again)

    # A second run resumes: already split videos are skipped, unless overwrite is set.
    assert all(r.skipped for r in batch_split(library, out, SplitOptions(recursive=True)))
    redo = batch_split(library, out, SplitOptions(overwrite=True))
    assert [r.source.name for r in redo] == ["three.mp4"] and len(redo[0].clips) == 3


def test_fast_mode_and_output_inside_input(library, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "three.mp4").write_bytes((library / "three.mp4").read_bytes())
    out = src / "clips"
    first = batch_split(src, out, SplitOptions(accurate=False, recursive=True))
    assert len(first) == 1 and first[0].clips and first[0].clips[0].suffix == ".mp4"
    # The output folder sits inside the input, but its clips are never treated as new sources.
    assert find_videos(src, recursive=True, exclude=out.resolve()) == [src / "three.mp4"]


def test_cli_dry_run_writes_nothing(library, tmp_path, capsys):
    out = tmp_path / "nothing"
    assert main(["split", str(library), str(out), "--dry-run"]) == 0
    assert "three.mp4: 3 scenes" in capsys.readouterr().out
    assert not out.exists()

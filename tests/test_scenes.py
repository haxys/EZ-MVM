import csv
import shutil

import numpy as np
import pytest
from conftest import make

from ezmvm.storage import load_project, save_project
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


def test_cut_clip_at_a_chosen_frame(media, tmp_path):
    from ezmvm.media import probe
    from ezmvm.scenes import cut_clip

    src = tmp_path / "long.mp4"
    shutil.copy(media / "a.mp4", src)  # 5 s at 25 fps
    parts = cut_clip(src, [2.0])
    assert [p.name for p in parts] == ["long_a.mp4", "long_b.mp4"]
    assert src.exists()  # the source is kept
    assert abs(probe(parts[0]).duration - 2.0) < 0.05 and abs(probe(parts[1]).duration - 3.0) < 0.05
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".ezmvm-cut")]  # no temp folder left
    # Cutting again never overwrites the first parts.
    again = cut_clip(src, [1.0])
    assert [p.name for p in again] == ["long_a (2).mp4", "long_b (2).mp4"]
    with pytest.raises(ValueError):
        cut_clip(src, [0.0])


def test_clip_parts_carry_beats_and_trims():
    from ezmvm.config import Clip

    c = Clip("clips/x.mp4", start=1.0, end=8.0, beats=[0.5, 2.0, 5.5, 7.0])
    a, b, d = c.parts([3.0, 6.0], ["clips/x_a.mp4", "clips/x_b.mp4", "clips/x_c.mp4"])
    assert (a.path, a.start, a.end, a.beats) == ("clips/x_a.mp4", 1.0, None, [0.5, 2.0])
    assert (b.start, b.end, b.beats) == (0.0, None, [2.5])
    assert (d.start, d.end, d.beats) == (0.0, 2.0, [1.0])
    with pytest.raises(ValueError):
        c.parts([3.0], ["only_one.mp4"])


def test_cut_cli_replaces_the_clip_in_a_project(media, tmp_path):
    from ezmvm.config import Clip, Project

    src = tmp_path / "long.mp4"
    shutil.copy(media / "a.mp4", src)
    p = Project(base_dir=tmp_path)
    p.clips = [Clip("long.mp4", beats=[1.0, 4.0]), Clip(str(media / "b.mp4"))]
    save_project(p, tmp_path / "p.toml")
    assert main(["cut", str(src), "2.5", "--project", str(tmp_path / "p.toml")]) == 0
    back = load_project(tmp_path / "p.toml")
    assert [(c.path, c.beats) for c in back.clips[:2]] == [("long_a.mp4", [1.0]), ("long_b.mp4", [1.5])]
    assert len(back.clips) == 3


# --------------------------------------------------------------------------- shortest scene (Kristen, 2026-12-06)
def test_enforce_min_length_merges_forward_and_folds_the_tail():
    from ezmvm.scenes import enforce_min_length
    assert enforce_min_length([1.0, 1.3, 4.5], end=6.0, min_length=0.6) == [1.0, 4.5]
    assert enforce_min_length([1.0, 5.7], end=6.0, min_length=0.6) == [1.0]   # short tail joins the scene before
    assert enforce_min_length([0.2, 3.0], end=6.0, min_length=0.6) == [3.0]   # short opening joins the next
    assert enforce_min_length([1.0, 1.3], end=6.0, min_length=0.0) == [1.0, 1.3]


def _fixed_cuts_registry(cuts):
    from ezmvm.plugins import SceneDetector

    class Fixed(SceneDetector):
        name = "fixed"

        def detect(self, frames, duration=None):
            for _ in frames:
                pass
            return list(cuts)

    reg = default_registry()
    reg.register(Fixed)
    return reg


def test_a_detector_that_ignores_the_shortest_scene_cannot_make_snippets(library, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    shutil.copy(library / "three.mp4", src / "three.mp4")
    reg = _fixed_cuts_registry([2.0, 2.2, 4.9])   # a 0.2 s scene and a 0.1 s tail
    res = batch_split(src, tmp_path / "out", SplitOptions(detector="fixed", min_length=0.6), registry=reg)[0]
    assert res.cuts == pytest.approx([2.0])
    assert [p.name for p in res.clips] == ["three_scene001.mp4", "three_scene002.mp4"]


def test_a_tail_past_the_last_frame_counts_as_short(tmp_path):
    # The sound runs 2 s past the picture: the container says 6 s, the picture ends at 4 s.
    src = tmp_path / "src"
    src.mkdir()
    make(src / "long_sound.mp4", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=4", "-f", "lavfi", "-i",
         "sine=d=6")
    reg = _fixed_cuts_registry([2.0, 3.8])
    res = batch_split(src, tmp_path / "out", SplitOptions(detector="fixed", min_length=0.6, dry_run=True),
                      registry=reg)[0]
    assert res.cuts == pytest.approx([2.0])


def test_fast_mode_drops_snippets_made_by_keyframe_snapping(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    # Keyframes at 0, 2.0 and 2.2 only: cuts at 1.5 and 2.15 snap to 2.0 and 2.2, a 0.2 s snippet.
    make(src / "gop.mp4", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=5", "-c:v", "libx264", "-g", "1000",
         "-sc_threshold", "0", "-force_key_frames", "2.0,2.2")
    reg = _fixed_cuts_registry([1.5, 2.15])
    out = tmp_path / "out"
    res = batch_split(src, out, SplitOptions(detector="fixed", min_length=0.6, accurate=False), registry=reg)[0]
    assert res.dropped == 1
    assert [p.name for p in res.clips] == ["gop_scene001.mp4", "gop_scene002.mp4"]   # renumbered, no gap
    assert sorted(p.name for p in out.glob("*.mp4")) == [p.name for p in res.clips]
    assert all(probe(p).duration >= 0.6 for p in res.clips)
    rows = list(csv.DictReader((out / "scenes.csv").open()))
    assert [r["clip"] for r in rows] == ["gop_scene001.mp4", "gop_scene002.mp4"]
    assert float(rows[1]["start"]) == pytest.approx(2.2, abs=0.1)


def test_sensitivity_goes_up_for_more_cuts():
    from ezmvm.builtin.scenes import sensitivity_to_threshold
    assert detector().threshold == 3.0 == sensitivity_to_threshold(2)   # default sensitivity 2
    assert detector(sensitivity=3).threshold < 3.0                      # higher sensitivity, lower bar
    assert detector(sensitivity=3, threshold=4.0).threshold == 4.0      # a raw threshold still wins
    seq = frames((30, pan(6)), (30, lambda k: np.clip(pan(6)(30 + k).astype(int) + 40, 0, 255).astype(np.uint8)))
    assert len(detector(sensitivity=5).detect(seq)) >= len(detector(sensitivity=1).detect(seq))


def zoom_cut(seed, zoom):
    img = big_scene(seed)[50:122, 0:128]
    h, w = img.shape[:2]
    ys = (np.arange(h) * (1 - zoom) + h * zoom / 2).astype(int)
    xs = (np.arange(w) * (1 - zoom) + w * zoom / 2).astype(int)
    return frames((30, lambda k: img), (30, lambda k: img[ys][:, xs]))


def test_sensitivity_scale_matches_the_mental_model():
    # 0.5: only cuts where most of the picture changes; a cut to a slight zoom slips by.
    assert detector(sensitivity=0.5).detect(frames((30, pan(1)), (30, pan(2)))) == pytest.approx([30 / FPS])
    assert detector(sensitivity=0.5).detect(zoom_cut(1, 0.05)) == []
    # 1 and up (the default 2 included): the slight-zoom cut counts, a steady pan still doesn't.
    for s in (1, 2):
        assert detector(sensitivity=s).detect(zoom_cut(1, 0.05)) == pytest.approx([30 / FPS])
        assert detector(sensitivity=s).detect(frames((60, pan(1)))) == []


def test_cli_sensitivity_flag(library, tmp_path, capsys):
    assert main(["split", str(library), str(tmp_path / "x"), "--dry-run", "--sensitivity", "2"]) == 0
    assert "three.mp4: 3 scenes" in capsys.readouterr().out


# --------------------------------------------------------------------------- fades (Kristen, 2026-12-06)
def still(seed):
    img = big_scene(seed)[50:122, 0:128]
    return lambda k: img


def dissolve(a, b, n):
    def frame(k):
        w = (k + 1) / (n + 1)
        return ((1 - w) * a(0).astype(np.float32) + w * b(0).astype(np.float32)).round().astype(np.uint8)
    return frame


def through_black(a, b, n):
    def frame(k):
        half = n / 2
        w = abs(k + 0.5 - half) / half     # 1 -> 0 (black) -> 1
        src = a(0) if k < half else b(0)
        return (src.astype(np.float32) * w).round().astype(np.uint8)
    return frame


def test_a_quick_dissolve_splits_at_its_midpoint_from_sensitivity_3():
    seq = frames((40, still(1)), (15, dissolve(still(1), still(2), 15)), (40, still(2)))
    assert detector(sensitivity=2).detect(seq) == []                       # default: fades stay inside a clip
    assert detector(sensitivity=3).detect(seq) == pytest.approx([47 / FPS], abs=2 / FPS)


def test_a_long_subtle_dissolve_needs_more_sensitivity():
    seq = frames((40, still(3)), (32, dissolve(still(3), still(4), 32)), (40, still(4)))   # 1.3 s
    assert detector(sensitivity=3).detect(seq) == []
    assert detector(sensitivity=2).detect(seq) == []      # nor do its edges count as hard cuts
    assert detector(sensitivity=5).detect(seq) == pytest.approx([56 / FPS], abs=2 / FPS)


def test_a_fade_through_black_splits_at_the_dark_point():
    seq = frames((40, still(5)), (16, through_black(still(5), still(6), 16)), (40, still(6)))
    assert detector(sensitivity=3).detect(seq) == pytest.approx([48 / FPS], abs=2 / FPS)


def test_fade_detection_leaves_pans_and_flashes_alone():
    a = pan(5, speed=2)
    white = np.full((72, 128, 3), 255, np.uint8)
    flash = frames((30, a), (2, lambda k: white), (30, lambda k: a(32 + k)))
    assert detector(sensitivity=5).detect(flash) == []
    assert detector(sensitivity=3).detect(frames((40, still(7)), (60, pan(7)))) == []    # a pan that starts


def test_a_hard_cut_into_a_camera_move_still_counts():
    assert detector().detect(frames((40, still(8)), (40, pan(9)))) == pytest.approx([40 / FPS])


def test_fades_in_real_video(tmp_path):
    a, b = "testsrc2=s=160x90:r=25:d=3", "smptebars=s=160x90:r=25:d=3"
    for kind, at in (("fade", 2.5), ("fadeblack", 2.34)):   # FFmpeg's fadeblack is black at 2.32-2.4
        path = make(tmp_path / f"{kind}.mp4", "-f", "lavfi", "-i", a, "-f", "lavfi", "-i", b, "-filter_complex",
                    f"[0][1]xfade=transition={kind}:duration=0.6:offset=2.2,format=yuv420p")
        assert detect_cuts(path, detector(sensitivity=2))[0] == []
        assert detect_cuts(path, detector(sensitivity=3))[0] == pytest.approx([at], abs=0.15), kind

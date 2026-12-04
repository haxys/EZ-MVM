"""Render cache: unchanged shots, segments and final passes are reused; changes re-render only what they touch."""

import os
import shutil

import pytest

from ezmvm import render_cache
from ezmvm.config import Clip, Project
from ezmvm.render import Renderer


@pytest.fixture(autouse=True)
def fresh_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("EZMVM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("EZMVM_RENDER_CACHE_GB", raising=False)


def project(media, tmp_path):
    for src, name in (("a.mp4", "a.mp4"), ("a.mp4", "b.mp4"), ("song.wav", "song.wav")):
        if not (tmp_path / name).exists():
            shutil.copy(media / src, tmp_path / name)
    p = Project(base_dir=tmp_path, clips=[Clip("a.mp4"), Clip("b.mp4")])
    p.audio.path = "song.wav"
    p.output.path = str(tmp_path / "out.mp4")
    p.output.width, p.output.height, p.output.fps = 160, 90, 12
    p.output.preset = "ultrafast"
    p.beats.every = 2
    p.transitions.pool = ["fade", "cut"]
    p.variety.clips = False  # a, b, a, b...: easy to say which shots use which clip
    return p


def run(p):
    r = Renderer(p)
    out = r.render()
    return r.cache, out


def test_second_render_reuses_everything(media, tmp_path):
    p = project(media, tmp_path)
    first, out = run(p)
    assert first.hits == 0 and first.misses > 0
    size = out.stat().st_size
    second, out = run(p)
    assert second.misses == 0 and second.hits == first.misses
    assert out.stat().st_size == size


def test_changed_clip_rerenders_only_its_shots(media, tmp_path):
    p = project(media, tmp_path)
    first, _ = run(p)
    st = (tmp_path / "b.mp4").stat()
    os.utime(tmp_path / "b.mp4", ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))  # "edited" clip
    second, _ = run(p)
    assert second.hits > 0  # shots of a.mp4
    assert second.misses > 0  # shots of b.mp4, their segments, the final picture


def test_settings_change_misses(media, tmp_path):
    p = project(media, tmp_path)
    run(p)
    p.output.crf = 30  # final picture only
    second, _ = run(p)
    assert second.misses >= 1 and second.hits >= 1


def test_cache_off(media, tmp_path, monkeypatch):
    monkeypatch.setenv("EZMVM_RENDER_CACHE_GB", "0")
    p = project(media, tmp_path)
    run(p)
    second, _ = run(p)
    assert second.hits == 0 and render_cache.size_bytes() == 0


def test_prune_keeps_recent(tmp_path):
    d = render_cache.folder()
    d.mkdir(parents=True)
    for n in range(4):
        f = d / f"{n}.mp4"
        f.write_bytes(b"x" * 1000)
        os.utime(f, (n * 100, n * 100))
    render_cache.prune(limit=2500)
    assert sorted(p.name for p in d.iterdir()) == ["2.mp4", "3.mp4"]
    assert render_cache.clear() == 2000 and not d.exists()


def test_content_defined_segments_only_change_locally():
    class TL:
        def __init__(self, n):
            self.shots = [None] * n

    r = Renderer(Project())
    keys = [f"{(k * 2654435761) % 2**32:08x}" for k in range(60)]
    before = r.segments(TL(60), keys)
    assert before[0][0] == 0 and before[-1][1] == 60
    assert all(3 <= b - a <= 24 for a, b in before[:-1])
    inserted = keys[:30] + ["deadbeef"] + keys[30:]
    after = r.segments(TL(61), inserted)
    as_keys = lambda segs, ks: {tuple(ks[a:b]) for a, b in segs}
    shared = as_keys(before, keys) & as_keys(after, inserted)
    assert len(shared) >= len(before) - 2  # only the segment(s) around the new shot differ

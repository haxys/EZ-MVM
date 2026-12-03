"""Caching that keeps the Timeline tab quick: probe results and the built timeline."""

import os
import shutil

import pytest

from ezmvm import media as m


@pytest.fixture
def counted(monkeypatch, tmp_path):
    """Count real FFmpeg probes, with a fresh cache folder."""
    monkeypatch.setenv("EZMVM_CACHE_DIR", str(tmp_path / "cache"))
    m.probe.cache_clear()
    calls = []
    real = m._probe
    monkeypatch.setattr(m, "_probe", lambda p: calls.append(p) or real(p))
    yield calls
    m.probe.cache_clear()


def test_probe_is_cached_across_path_spellings_and_restarts(counted, media, tmp_path):
    clip = tmp_path / "c.mp4"
    shutil.copy(media / "a.mp4", clip)
    first = m.probe(clip)
    assert m.probe(str(clip)) == first and m.probe(clip.parent / "." / "c.mp4").duration == first.duration
    assert len(counted) == 1
    m.probe.save_cache()
    assert (tmp_path / "cache" / "probe.json").exists()
    m.probe.cache_clear()  # as a fresh app start: read back from disk
    assert m.probe(clip).width == first.width and len(counted) == 1


def test_probe_cache_notices_a_replaced_file(counted, media, tmp_path):
    clip = tmp_path / "c.mp4"
    shutil.copy(media / "a.mp4", clip)
    assert m.probe(clip).orientation == "horizontal"
    shutil.copy(media / "tall.mp4", clip)
    st = clip.stat()
    os.utime(clip, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert m.probe(clip).orientation == "vertical" and len(counted) == 2
    with pytest.raises(FileNotFoundError):
        m.probe(tmp_path / "nope.mp4")

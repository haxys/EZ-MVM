"""Song analysis: where the beats are and how loud the song is, for the renderer, CLI and GUI alike."""

from .analysis import (ANALYSIS_SR, SongAnalysis, analyse_samples, analyse_song, audio_window, detect_beats,
                       make_beat_detector, song_key)

__all__ = ["ANALYSIS_SR", "SongAnalysis", "analyse_samples", "analyse_song", "audio_window", "detect_beats",
           "make_beat_detector", "song_key"]

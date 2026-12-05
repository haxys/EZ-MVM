"""Song analysis: where the beats are, how loud the song is and where its sections change, for the renderer,
CLI and GUI alike."""

from .analysis import (ANALYSIS_SR, SongAnalysis, analyse_samples, analyse_song, audio_window, detect_beats,
                       make_beat_detector, song_key, suggest_song_sections)
from .sections import SectionOptions, SuggestedSection, suggest_sections

__all__ = ["ANALYSIS_SR", "SectionOptions", "SongAnalysis", "SuggestedSection", "analyse_samples", "analyse_song",
           "audio_window", "detect_beats", "make_beat_detector", "song_key", "suggest_sections",
           "suggest_song_sections"]

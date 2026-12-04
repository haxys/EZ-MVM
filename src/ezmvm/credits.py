"""Credits layout: how big, how long and how fast, kept Qt- and FFmpeg-free so the GUI can show it too."""
from __future__ import annotations

from dataclasses import dataclass

from .choreography import CreditsSettings

READ_SECONDS = 7.0      # at the auto speed a line takes this long to cross the screen
MIN_READ_SECONDS = 3.5  # faster than this and most people can't read a line before it's gone
STATIC_DURATION = 6.0   # a static card with duration = 0
LINE_SPACING = 1.5      # line pitch as a multiple of the font size


@dataclass
class CreditsPlan:
    duration: float  # seconds on screen
    start: float     # where the credits begin on the main timeline (overlap) or 0 (append)
    fontsize: int    # pixels, at the frame height being rendered
    spacing: int     # line pitch in pixels
    block: int       # height of the whole list in pixels
    height: int      # frame height
    speed: float     # pixels per second the lines move up; 0 = static card
    shortened: bool  # overlap credits were cut to fit inside the video

    @property
    def read_seconds(self) -> float:
        """How long one line stays on screen (inf for a static card)."""
        return self.height / self.speed if self.speed else float("inf")

    @property
    def too_fast(self) -> bool:
        return self.read_seconds < MIN_READ_SECONDS

    def line_y(self, i: int, t: str = "t") -> str:
        """FFmpeg expression for the top of line i at time t (seconds since the credits began)."""
        if not self.speed:
            return f"{(self.height - self.block) // 2 + i * self.spacing}"
        return f"{self.height + i * self.spacing}-{self.speed:.4f}*({t})"

    def line_window(self, i: int) -> tuple[float, float]:
        """Seconds (since the credits began) during which line i is at least partly on screen."""
        if not self.speed:
            return 0.0, self.duration
        enter = i * self.spacing / self.speed
        leave = (self.height + (i + 1) * self.spacing) / self.speed
        return max(0.0, enter), min(self.duration, leave)


def plan_credits(c: CreditsSettings, height: int, out_height: int, main_duration: float) -> CreditsPlan:
    """Lay out the credits for a frame `height` px tall (`out_height` is the final video's, for scaling)."""
    fontsize = max(8, int(c.fontsize * height / out_height))
    spacing = int(fontsize * LINE_SPACING)
    n = max(1, len(c.lines))
    block = spacing * n
    if c.duration > 0:
        duration = c.duration
    elif c.scroll:
        duration = READ_SECONDS * (height + block) / height  # same in the animatic and the final video
    else:
        duration = STATIC_DURATION
    start, shortened = 0.0, False
    if c.placement == "overlap":
        if duration > main_duration:
            duration, shortened = main_duration, True
        start = main_duration - duration
    duration, start = round(duration, 3), round(start, 3)
    speed = (height + block) / duration if c.scroll and duration > 0 else 0.0
    return CreditsPlan(duration=duration, start=start, fontsize=fontsize, spacing=spacing,
                       block=block, height=height, speed=speed, shortened=shortened)

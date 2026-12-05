# Intro, watermark and credits

All three live on the app's *Intro, watermark, credits* tab, each in a box you tick to turn on.

## Intro or logo opener

Something played before the video: a video clip, or a logo image.

- **A clip** plays in full before the video. Its `duration` only sizes the placeholder in an animatic while
  the file doesn't exist yet.
- **A logo image** (PNG or SVG, transparency kept; WebP, JPEG and BMP work too) becomes a logo opener: the
  logo fades in from black on a plain background, holds, and fades back to black before the video.

```toml
[intro]
path = "logo.svg"     # or "intro.mp4"
duration = 3.0        # logo opener: this long in all
fade = 1.0            # logo opener: seconds of fade in, and of fade out (at most half the opener)
scale = 0.5           # logo opener: the logo fits in this fraction of the frame's width and height
background = "black"  # logo opener: a color name or #RRGGBB
```

## Watermark

An image in the corner of your choice, or centred. PNG and SVG logos keep their transparency; SVGs are drawn
at the size they appear, so they stay sharp.

```toml
[[overlays]]
type = "watermark"
path = "logo.png"           # PNG or SVG (transparency kept), WebP or JPEG
position = "bottom-right"   # bottom-left, top-right, top-left or center
opacity = 0.6
scale = 0.12                # width as a fraction of the video's width
# margin = 32               # pixels from the edge (default: 3% of the frame height)
```

Overlays are plugins, so others can be added the same way (`[[overlays]]` with another `type`).

## Credits

Scrolling credits, either after the video (over a color or an image) or rolling over its last seconds with
the footage darkened behind them.

```toml
[credits]
lines = ["Song: Artist - Title", "Footage: Show Name", "Edited by: You"]
duration = 0.0        # 0 = Auto: scroll at a comfortable reading speed (a static card: 6 s)
scroll = true         # false = one static card
placement = "append"  # after the video, or "overlap" to roll over its last seconds
dim = 0.6             # overlap: how much to darken the footage behind the text (0-1)
background = "black"  # appended credits: a color, or an image file
fontsize = 48
color = "white"
# font = "fonts/MyFont.ttf"   # a .ttf or .otf; default: a system font
```

The app shows how long the credits will run and whether they'll be readable at that speed.

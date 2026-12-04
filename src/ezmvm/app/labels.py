"""Words the front ends show for model settings. UI text lives here, not in the choreography model."""

# (setting, checkbox text, tooltip) for each [variety] toggle; for the GUI's Settings tab and section panel.
VARIETY_LABELS = (
    ("clips", "Varied clips", "Spread shots across source videos: never the same video twice in a row, every "
                              "clip used before one repeats."),
    ("transitions", "Mix transitions", "Pick each transition at random from the ticked ones instead of cycling."),
    ("lengths", "Mixed shot lengths", "Split bars into shots of different lengths (2+1+1, 4, 2+2...). Every bar "
                                      "line still cuts; Shortest shot still applies."),
    ("syncopation", "Syncopation", "Now and then cut half a beat before the bar line, or play a 3+3+2 rhythm "
                                   "across a bar. Phrase lines (every 4th) stay on the beat."),
    ("layouts", "Varied layouts", "Fill gaps with patterns: changing layouts, clips that carry over between "
                                  "shots (a vertical clip holding the centre while others drop in at the sides)."),
    ("swing", "Swing", "Off-beat cuts land late, like swung eighths. Needs off-beat cuts (Syncopation) to show."),
)
WILD_CARD_LABEL = ("wild", "Wild Card", "Every kind of variety except Swing on in this section.")

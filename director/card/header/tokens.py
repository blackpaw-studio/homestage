"""The header's design tokens, in frame pixels (docs/design/live-activity/README.md, "Tokens")."""

from __future__ import annotations

FRAME = 1088
MARGIN = 64

CLOCK_PX = 110
CLOCK_BASE = 140  # cap top at 60, cap centre at 100
LABEL = "#f3f3f3"

# The header reserve: the island's bottom (174) + 16. Square NP art starts here; a text body's first cap line
# sits 24 below it.
RESERVE = 190
BODY_TOP = RESERVE + 24

# The soft dark copy of the glyphs under the clock, for legibility over bright art: blur (frame units), opacity.
CLOCK_HALO = (14.0, 0.9)

# ---- the island (an opaque capsule beside the clock) ---------------------------------------------------------

SECONDARY = "#8e8e93"  # secondaryLabel (#ebebf5 at 60 %) on the island's black
ISLAND_FILL = "#000000"
BLUE = "#0091ff"  # rain, and the raindrops' hue
RED = "#ff4245"  # a live game, a severe weather alert
ORANGE = "#ff8a1f"  # a moderate weather alert (apart from the card's gold, which is for the minor ones)

ISLAND_TOP = 26  # the island is centred on the clock's cap (cap centre 100)
ISLAND_H = 148  # a capsule: radius 74
ISLAND_RADIUS = ISLAND_H / 2
ISLAND_GAP = 32  # clock slot → island
INSET_V = 24  # least ink inset, top and bottom
EDGE = 62  # every element starts at least this far in from either end: (74 - 24) + 12
SYMBOL = 60  # leading symbol
SYMBOL_GAP = 22  # symbol → text
KEYLINE = 2  # px, inside the capsule's edge

# Type scale (px): title and body at 600; line spacing is the gap between their cap blocks. The score's numerals are
# the hero at 700; the footnote sets its status block and abbreviations.
HERO, TITLE, BODY, FOOTNOTE = 76, 52, 44, 40
LINE_GAP = 16
DESCENDER = 0.21  # Inter's y/g descender per px

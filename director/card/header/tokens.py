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

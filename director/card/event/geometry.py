"""Where things are on the event card, in pixels of the 1088 square it is drawn at."""

from __future__ import annotations

SIDE = 1088
CENTRE = SIDE // 2
HORIZON = 818  # the water starts here
NAME_BASE = 744  # the name's baseline
SHRINK = 4  # light is gathered on a canvas this much smaller, then scaled up
QUARTER = SIDE // SHRINK

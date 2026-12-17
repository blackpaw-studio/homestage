"""Info card sources: a card drawn by the director from Home Assistant state, encoded as video."""

from director.config import SizeConfig

CARD_FPS = 2  # content changes slowly; risk 1 in the plan: raise to 5, then 15, if the device balks
CARD_SIZE_DEFAULT = SizeConfig(w=1088, h=1088)
DESIGN_SIZE = 2160  # every layout measurement is in units of a 2160 square
# What a card's encoder runs at, and what the header's transitions are painted at: 30 fps, so the island's spring
# (about 550 ms) shows 16 frames instead of 8. A rawvideo pipe is timed by frame count, so a card at rest is re-sent
# its cached frame at this rate (no repaint; the cost is in ffmpeg and the pipe, measured by scripts/header-cpu.py).
# Renders still keep to CARD_FPS; only the cheap header-only repaints of a transition come this fast. A stream's
# header moves at its video's frame rate whatever this says (the overlay is composited per video frame).
ENCODE_FPS = 30

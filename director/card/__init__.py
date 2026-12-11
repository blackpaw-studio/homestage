"""Info card sources: a card drawn by the director from Home Assistant state, encoded as video."""

from director.config import SizeConfig

CARD_FPS = 2  # content changes slowly; risk 1 in the plan: raise to 5, then 15, if the device balks
CARD_SIZE_DEFAULT = SizeConfig(w=1088, h=1088)
DESIGN_SIZE = 2160  # every layout measurement is in units of a 2160 square
# What a card's encoder runs at, and what the header's transitions are painted at (live-activities plan, step 4.1):
# the lowest fixed rate that shows at least 4 frames in a 400 ms transition. libx264 for a card costs about 5 % of a
# core at CARD_FPS and about 14 % at 10 fps. Renders still keep to CARD_FPS; only the cheap header-only repaints of
# a transition come this fast.
ENCODE_FPS = 10

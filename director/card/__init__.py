"""Info card sources: a card drawn by the director from Home Assistant state, encoded as video."""

from director.config import SizeConfig

CARD_FPS = 2  # content changes slowly; risk 1 in the plan: raise to 5, then 15, if the device balks
CARD_SIZE_DEFAULT = SizeConfig(w=1088, h=1088)
DESIGN_SIZE = 2160  # every layout measurement is in units of a 2160 square
ENCODE_FPS = 15  # provisional (step 4.1 of the live-activities plan): the rate a transition is encoded at

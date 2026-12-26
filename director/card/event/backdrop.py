"""The lake at dusk: two plates of it, mixed by a warmth that drifts along the horizon."""

from __future__ import annotations

import math

from PIL import Image, ImageChops

from director.card.event.assets import COOL, EMBER, WARM, load_art
from director.card.event.geometry import HORIZON, QUARTER, SHRINK, SIDE

SKY = (0, 0, SIDE, HORIZON)
WATER = (0, HORIZON, SIDE, SIDE)
Box = tuple[int, int, int, int]
_HALF = [v // 2 for v in range(256)]


class Backdrop:
    def __init__(self) -> None:
        cool, warm = load_art(COOL), load_art(WARM)
        self._plates = {box: (warm.crop(box), cool.crop(box)) for box in (SKY, WATER)}
        self._ember = load_art(EMBER).point(_HALF)

    def part(self, box: Box, t: float) -> Image.Image:
        """SKY or WATER as it is at `t`. The warmth moves less than one level between the refreshes the scene makes."""
        warm, cool = self._plates[box]
        warmth = self._warmth(t).resize(warm.size, Image.Resampling.BILINEAR, box=tuple(v / SHRINK for v in box))
        return Image.composite(warm, cool, warmth)

    def _warmth(self, t: float) -> Image.Image:
        warmth = Image.new("L", (QUARTER, QUARTER), round(70 + 45 * math.sin(t * .21)))
        x = round(-QUARTER * .5 + QUARTER * .28 * math.sin(t * .09))
        ember = self._ember.crop((-x, QUARTER // 2, -x + QUARTER, QUARTER // 2 + QUARTER))
        return ImageChops.add(warmth, ember)

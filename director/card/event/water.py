"""The sky's light on the water: flipped, squashed and broken into rows that slide with the ripples, and under each
lantern a column of slivers."""

from __future__ import annotations

import math
from collections.abc import Iterable

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from director.card.event.choreography import LanternPose
from director.card.event.ease import clamp
from director.card.event.geometry import HORIZON, QUARTER, SHRINK, SIDE

DEPTH = SIDE - HORIZON
_ROWS = DEPTH // SHRINK + 1
_HALF = SIDE // 2, DEPTH // 2  # the slivers are drawn at half size
_DULL = [round(v * .7) for v in range(256)] * 3
_SLIVER = (255, 176, 92)


def _haze(light: Image.Image, t: float) -> Image.Image:
    source = (light.crop((0, 0, QUARTER, HORIZON // SHRINK)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
              .resize((QUARTER + 16, _ROWS + 24), Image.Resampling.BILINEAR))
    out = Image.new("RGB", (QUARTER, _ROWS))
    for row in range(_ROWS):
        k = row / _ROWS  # nearer the viewer, the ripples are wider
        slide = (1.0 + 3.0 * k) * (math.sin(row * (.9 - .5 * k) - t * 1.6) + .5 * math.sin(row * .31 + t * .9))
        x = 8 + round(slide)
        out.paste(source.crop((x, row + 4, x + QUARTER, row + 5)), (0, row))
    return out.point(_DULL)


def _column(draw: ImageDraw.ImageDraw, p: LanternPose, t: float) -> None:
    top = (HORIZON - 10 - p.y) * .37 / 2
    count = 3 + p.h / 9
    for j in range(math.ceil(count)):
        k = clamp((top + j * 5) / _HALF[1])
        y = top + j * (2.6 + 4.2 * k)
        if y > _HALF[1]:
            return
        along = j / count
        width = (1.0 + p.h * .20) * (1 - .55 * along) * (.72 + .38 * math.sin(y * .9 - t * 3.0 + p.x))
        x = p.x / 2 + (1 + 5.5 * k) * math.sin(y * .55 - t * 2.0) * .8
        thick = .5 + 1.5 * k
        # the last sliver comes in gradually as the lantern grows
        light = p.on * (1 - .75 * along) * (.9 - .45 * k) * min(1.0, count - j)
        draw.ellipse((x - width, y - thick, x + width, y + thick), fill=tuple(round(c * light) for c in _SLIVER))


def reflection(light: Image.Image, poses: Iterable[LanternPose], t: float) -> Image.Image:
    """What the water adds to its own colour, SIDE wide and DEPTH tall. `light` is the sky's, a quarter of the size."""
    slivers = Image.new("RGB", _HALF)
    draw = ImageDraw.Draw(slivers)
    for p in poses:
        if p.layer != "near" and p.on >= .05 and p.y > -60:
            _column(draw, p, t)
    haze = _haze(light, t).resize(_HALF, Image.Resampling.BILINEAR)
    lit = ImageChops.screen(slivers.filter(ImageFilter.GaussianBlur(1.1)), haze)
    return lit.resize((SIDE, DEPTH), Image.Resampling.BILINEAR)

"""The birthday's lake, hours later: its own plate, darker and bluer, and what the water shows of the sky."""

from __future__ import annotations

import math

from PIL import Image, ImageChops, ImageFilter

from director.card.event.assets import COOL, load_art
from director.card.event.ease import lerp, smooth
from director.card.event.geometry import HORIZON as ART_HORIZON
from director.card.event.geometry import QUARTER, SIDE
from director.card.event.new_year.light import BICUBIC, BILINEAR, noise, scaled

HORIZON = 936  # lower than the birthday's, so the year can stand large above the water
DEPTH = SIDE - HORIZON
_GRAIN = 2.4  # fine, so the dark gradients do not band
_SKY_SEED, _WATER_SEED, _SMOKE_SEED = 41, 43, 47
_BRONZE = scaled(.62) + scaled(.46) + scaled(.34)  # ivory seen in dark water


def _graded(art: Image.Image, gains: tuple[float, float, float], seed: int) -> Image.Image:
    toned = art.point([round(v * g) for g in gains for v in range(256)])
    grain = noise(art.size, _GRAIN, seed)
    return ImageChops.add(toned, Image.merge("RGB", [grain] * 3), 1, -127)


class Night:
    """The sky, the water and the smoke in the air, as they are before anything lights them."""

    def __init__(self) -> None:
        art = load_art(COOL).convert("RGB")
        sky = art.crop((0, 0, SIDE, ART_HORIZON)).resize((SIDE, HORIZON), BICUBIC)
        self.sky = _graded(sky, (.62, .50, .74), _SKY_SEED)
        self.water = _graded(art.crop((0, ART_HORIZON, SIDE, ART_HORIZON + DEPTH)), (.55, .42, .62), _WATER_SEED)
        cloud = Image.new("L", (QUARTER, QUARTER))
        for i, (cells, share) in enumerate(((5, .5), (11, .3), (26, .2))):  # smoke, for the light to catch
            octave = noise((cells, cells), 90, _SMOKE_SEED + i).resize(cloud.size, BICUBIC)
            cloud = ImageChops.add(cloud, octave.point(scaled(share)))
        self.smoke = Image.merge("RGB", [cloud.point([round(lerp(70, 255, smooth(v / 255))) for v in range(256)])] * 3)


def reflection(frame: Image.Image, light: Image.Image, t: float) -> Image.Image:
    """The words above the water and the light over it, flipped and broken into slivers that slide with the ripples."""
    half_w, rows, margin = SIDE // 2, DEPTH // 2, 24
    size = half_w + 2 * margin, rows + 1
    source = frame.resize(size, BILINEAR, box=(0, 560, SIDE, HORIZON - 4))
    source = source.transpose(Image.Transpose.FLIP_TOP_BOTTOM).point(_BRONZE)
    spread = light.resize(size, BILINEAR, box=(0, 0, light.width, light.height * .6))
    spread = spread.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    out = Image.new("RGB", (half_w, rows))
    calm = Image.new("L", (1, rows))
    pixels = []
    for row in range(rows):
        k = row / rows  # nearer the viewer, the ripples are wider and the picture fainter
        slide = (1 + 9 * k) * (math.sin(row * (1.25 - .5 * k) - t * 1.9) + .6 * math.sin(row * .37 + t * 1.1))
        x = margin + round(slide)
        out.paste(source.crop((x, row, x + half_w, row + 1)), (0, row))
        crest = .5 + .5 * math.sin(row * (1.7 - .8 * k) - t * 2.6 + 1.3 * math.sin(row * .23 + t * .7))
        pixels.append(round(255 * (1 - .75 * k) * lerp(1, .5 + .5 * crest, smooth(k * 4))))
    calm.putdata(pixels)
    out = ImageChops.multiply(out, Image.merge("RGB", [calm.resize(out.size)] * 3))
    lit = ImageChops.add(out.filter(ImageFilter.GaussianBlur((1.6, .5))),
                         spread.crop((margin, 0, margin + half_w, rows)))
    return lit.resize((SIDE, DEPTH), BILINEAR)

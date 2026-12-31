"""Light and colour: what glows is drawn in one channel, "heat", coloured by a ramp over it, and added."""

from __future__ import annotations

import random
from functools import lru_cache
from statistics import NormalDist

from PIL import Image, ImageChops

from director.card.event.ease import clamp, lerp

BILINEAR, BICUBIC = Image.Resampling.BILINEAR, Image.Resampling.BICUBIC
RGB = tuple[int, int, int]
# A ramp over heat: nothing, a deep edge, the colour, white-hot.
Ramp = tuple[tuple[float, RGB], ...]
GOLD: Ramp = ((0, (0, 0, 0)), (.22, (92, 36, 6)), (.5, (232, 138, 40)), (.78, (255, 214, 130)), (1, (255, 250, 232)))
ROSE: Ramp = ((0, (0, 0, 0)), (.22, (96, 8, 34)), (.5, (244, 66, 92)), (.78, (255, 168, 160)), (1, (255, 244, 238)))
ICE: Ramp = ((0, (0, 0, 0)), (.22, (6, 44, 92)), (.5, (48, 156, 224)), (.78, (164, 226, 250)), (1, (244, 252, 255)))
EMBER: Ramp = ((0, (0, 0, 0)), (.22, (80, 24, 4)), (.5, (206, 98, 26)), (.78, (250, 176, 84)), (1, (255, 236, 196)))
_STEPS = 24


def _at(ramp: Ramp, v: float) -> tuple[float, ...]:
    (a, low), (b, high) = next((p, q) for p, q in zip(ramp, ramp[1:]) if v <= q[0])
    return tuple(lerp(x, y, (v - a) / (b - a)) for x, y in zip(low, high))


@lru_cache(maxsize=512)
def _palette(ramp: Ramp, cooled: int, level: int) -> list[int]:
    k = cooled / _STEPS
    return [round(lerp(x, y, k) * level / _STEPS)
            for v in range(256) for x, y in zip(_at(ramp, v / 255), _at(EMBER, v / 255))]


def coloured(heat: Image.Image, ramp: Ramp, cooled: float = 0.0, level: float = 1.0) -> Image.Image:
    """`heat` (mode P) in the ramp's colours, on its way to ember by `cooled`. It changes `heat`'s palette, so one
    picture is coloured by one thread at a time."""
    heat.putpalette(_palette(ramp, round(clamp(cooled) * _STEPS), round(clamp(level) * _STEPS)))
    return heat.convert("RGB")


def add(frame: Image.Image, light: Image.Image, x: int, y: int) -> None:
    """Add `light` to `frame` with its corner at (x, y), clipped to the frame."""
    box = max(x, 0), max(y, 0), min(x + light.width, frame.width), min(y + light.height, frame.height)
    if box[0] >= box[2] or box[1] >= box[3]:
        return
    part = light.crop((box[0] - x, box[1] - y, box[2] - x, box[3] - y))
    frame.paste(ImageChops.add(frame.crop(box), part), box[:2])


def scaled(k: float) -> list[int]:
    return [min(255, round(v * k)) for v in range(256)]


def orb(size: int, power: float = 2.0) -> Image.Image:
    """A soft round light, mode L."""
    ramp = Image.radial_gradient("L").resize((size, size), BICUBIC)  # 0 in the middle, 255 at the edge's middle
    return ramp.point([round(255 * clamp(1 - v / 181) ** power) for v in range(256)])


def noise(size: tuple[int, int], sigma: float, seed: int) -> Image.Image:
    """Gaussian grain about 128, mode L: as Image.effect_noise, but the same every time."""
    normal = NormalDist(128, sigma)
    table = [int(min(255.0, max(0.0, normal.inv_cdf((v + .5) / 256)))) for v in range(256)]
    return Image.frombytes("L", size, random.Random(seed).randbytes(size[0] * size[1])).point(table)

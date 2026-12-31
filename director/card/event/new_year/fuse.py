"""The fuse that burns round in the last ten seconds, and the sparks adrift over the lake."""

from __future__ import annotations

import math
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from director.card import ENCODE_FPS
from director.card.event.ease import clamp, lerp, smooth
from director.card.event.geometry import CENTRE, QUARTER, SHRINK, SIDE
from director.card.event.new_year.lettering import FUSE_S, FUSE_Y
from director.card.event.new_year.light import BILINEAR, EMBER, GOLD, add, coloured, orb, scaled
from director.card.event.new_year.night import HORIZON

_R = 408  # the ring's radius


def _spark(rng: random.Random) -> Image.Image:
    size, over = 260, 2
    big = Image.new("L", (size * over, size * over))
    draw, c = ImageDraw.Draw(big), size * over / 2
    for _ in range(46):
        a, far = rng.uniform(0, math.tau), over * 112 * rng.uniform(.25, 1) ** 1.3
        near = far * rng.uniform(.25, .8)
        ends = [(c + math.cos(a) * r, c + math.sin(a) * r) for r in (near, far)]
        draw.line(ends, fill=round(rng.uniform(110, 255) * (1 - .45 * far / 224)), width=rng.choice((2, 3, 3, 4)))
    sharp = big.reduce(over)
    glow = sharp.filter(ImageFilter.GaussianBlur(5))
    return ImageChops.add(ImageChops.add(sharp, glow), orb(size, 3.4)).convert("P")


class Fuse:
    """A ring that burns round once in the last ten seconds. What has burned glows and cools; the spark leads it."""

    def __init__(self) -> None:
        size = self._size = 2 * _R + 80
        big = Image.new("L", (size * 2, size * 2))
        ImageDraw.Draw(big).ellipse((80 - 6, 80 - 6, size * 2 - 80 + 6, size * 2 - 80 + 6), outline=255, width=12)
        line = big.reduce(2)
        self._ring = ImageChops.add(line, line.filter(ImageFilter.GaussianBlur(9)).point(scaled(1.5)))
        self._sparks = tuple(_spark(random.Random(n)) for n in range(12))

    def draw(self, frame: Image.Image, light: Image.Image, t: float, level: float = 1.0) -> None:
        """`t` is seconds from midnight, from -FUSE_S to a little after it."""
        burned = 360 * clamp(1 + t / FUSE_S)
        heat = Image.new("L", (QUARTER, QUARTER))
        draw, steps = ImageDraw.Draw(heat), 48
        for i in range(steps):  # oldest first
            a = burned * i / steps
            behind = burned - a
            glow = .40 + .60 * math.exp(-behind / 34)
            glow *= max(smooth(a / 16), smooth((burned - 335) / 25))  # no hard end, until the ring closes
            draw.pieslice((-60, -60, QUARTER + 60, QUARTER + 60), a - 90, burned - 90, fill=round(255 * glow * level))
        burnt = heat.filter(ImageFilter.GaussianBlur(3)).resize(self._ring.size, BILINEAR)
        ring = ImageChops.multiply(self._ring, burnt).convert("P")
        corner = CENTRE - self._size // 2, FUSE_Y - self._size // 2
        lit = coloured(ring, GOLD)
        add(frame, lit, *corner)
        add(light, lit.reduce(SHRINK), corner[0] // SHRINK, corner[1] // SHRINK)
        if t < 0:
            a = math.radians(burned - 90)
            x, y = CENTRE + _R * math.cos(a), FUSE_Y + _R * math.sin(a)
            n = round(t * ENCODE_FPS)
            spark = coloured(self._sparks[n * 5 % len(self._sparks)], GOLD, level=smooth((t + FUSE_S) / .4))
            add(frame, spark, round(x) - spark.width // 2, round(y) - spark.height // 2)
            small = spark.reduce(SHRINK)
            add(light, small, round(x / SHRINK) - small.width // 2, round(y / SHRINK) - small.height // 2)


class Embers:
    """Sparks adrift: rising off the lake before midnight, falling from the shells after it."""

    COUNT = 38

    def __init__(self) -> None:
        rng = random.Random(31)
        self._sparks = tuple((rng.uniform(20, SIDE - 20), rng.uniform(7, 13), rng.random(), rng.uniform(0, 6.28),
                              rng.choice((0, 0, 1, 1, 2))) for _ in range(self.COUNT))
        self._dots = tuple(orb(size, 2.6).convert("P") for size in (9, 13, 19))

    def draw(self, frame: Image.Image, t: float, falling: bool, level: float) -> None:
        if level <= 0:
            return
        for x, period, phase, sway, kind in self._sparks:
            p = (phase + t / period) % 1
            y = lerp(120, HORIZON - 10, p) if falling else lerp(HORIZON - 10, 160, p)
            shine = smooth(p / .15) * (1 - smooth((p - .55) / .45)) * (.7 + .3 * math.sin(t * 5 + sway * 7))
            dot = coloured(self._dots[kind], EMBER, level=level * shine)
            add(frame, dot, round(x + 16 * math.sin(t * .8 + sway)), round(y))

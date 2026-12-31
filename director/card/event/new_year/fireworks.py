"""The shells: how each kind flies, drawn once when the card starts, and when and where each one breaks."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from director.card import ENCODE_FPS
from director.card.event.ease import smooth
from director.card.event.geometry import CENTRE, SHRINK
from director.card.event.new_year.light import GOLD, ICE, ROSE, Ramp, orb, scaled


@dataclass(frozen=True)
class Make:
    """How a kind of shell flies."""

    stars: int
    radius: float
    life: float  # seconds until the last star is out
    drag: float
    fall: float  # px / s²
    trail: float  # seconds of its own path a star leaves glowing
    width: float
    core: float = 0.0  # share of the stars that stay in a tighter, inner ball
    glitter: float = 0.0
    seed: int = 1


MAKES = {
    "willow": Make(170, 390, 4.4, 1.7, 175, 1.25, 1.9, glitter=.6, seed=4),
    "peony": Make(150, 290, 2.9, 2.4, 92, .52, 2.4, core=.30, glitter=.25, seed=9),
    "small": Make(72, 160, 2.2, 2.6, 70, .42, 1.9, glitter=.3, seed=17),
    "far": Make(34, 58, 1.7, 2.8, 16, .28, 1.3, seed=23),
}
_SEGMENTS = 9
_OVER = 2  # shells are drawn this much larger, then reduced


@dataclass(frozen=True)
class Cel:
    """One frame of a shell. Offsets are from where it broke."""

    heat: Image.Image
    at: tuple[int, int]
    small: Image.Image  # a quarter of the size, for the light it throws
    small_at: tuple[int, int]


def _directions(make: Make) -> list[tuple[float, float, float, float]]:
    """(x, y, depth, speed) of every star: an even sphere, a little ragged, seen from the front."""
    rng, golden = random.Random(make.seed), math.pi * (3 - math.sqrt(5))
    out = []
    for i in range(make.stars):
        z = 1 - 2 * (i + .5) / make.stars
        r, a = math.sqrt(1 - z * z), i * golden + rng.uniform(-.16, .16)
        inner = .46 if rng.random() < make.core else 1.0
        out.append((r * math.cos(a), r * math.sin(a), z, inner * rng.uniform(.88, 1.04)))
    return out


def _cel(make: Make, stars: list, age: float, rng: random.Random) -> Cel:
    reach = round(make.radius * 1.12) + 12
    drop = round(.5 * make.fall * make.life ** 2 / (1 + make.drag * .5)) + 12
    size = 2 * reach, 2 * reach + drop
    big = Image.new("L", (size[0] * _OVER, size[1] * _OVER))
    draw = ImageDraw.Draw(big)

    def place(star, t: float) -> tuple[float, float]:
        out = make.radius * star[3] * (1 - math.exp(-make.drag * t))
        sink = make.fall / make.drag * (t - (1 - math.exp(-make.drag * t)) / make.drag)
        return (reach + star[0] * out) * _OVER, (reach + star[1] * out + sink) * _OVER

    u = age / make.life
    burn = (1 - smooth((u - .42) / .58)) * (.86 + .14 * math.exp(-age * 6))
    lights = [burn * (.72 + .28 * s[2]) * (1 - make.glitter * smooth((u - .25) / .4) * rng.random()) for s in stars]
    paths = [[place(s, max(0.0, age - make.trail * j / _SEGMENTS)) for j in range(_SEGMENTS + 1)] for s in stars]
    for j in range(_SEGMENTS, 0, -1):  # tails first, so a head is never drawn over
        k = 1 - (j - 1) / _SEGMENTS
        for star, path, light in zip(stars, paths, lights):
            wide = max(1, round(make.width * _OVER * (.35 + .65 * k) * (.8 + .25 * star[2])))
            draw.line((path[j], path[j - 1]), fill=round(255 * light * k ** 1.5 * .8), width=wide)
    for star, path, light in zip(stars, paths, lights):
        r, (x, y) = make.width * _OVER * (.78 + .22 * star[2]), path[0]
        draw.ellipse((x - r, y - r, x + r, y + r), fill=round(255 * light))
    sharp = big.reduce(_OVER)
    flash = math.exp(-age * 9)
    if flash > .03:
        ball = orb(round(make.radius * .95), 2.4).point(scaled(.85 * flash))
        spot = Image.new("L", size)
        spot.paste(ball, (reach - ball.width // 2, reach - ball.height // 2))
        sharp = ImageChops.add(sharp, spot)
    heat = ImageChops.add(sharp, sharp.filter(ImageFilter.GaussianBlur(4)).point(scaled(.9)))
    box = heat.point([0] * 3 + [255] * 253).getbbox() or (reach, reach, reach + 1, reach + 1)
    small = heat.resize((size[0] // SHRINK, size[1] // SHRINK), Image.Resampling.BOX)
    inner = small.getbbox() or (0, 0, 1, 1)
    corner = reach // SHRINK
    return Cel(heat.crop(box).convert("P"), (box[0] - reach, box[1] - reach),
               small.crop(inner).convert("P"), (inner[0] - corner, inner[1] - corner))


def bake(make: Make) -> tuple[Cel, ...]:
    stars, rng = _directions(make), random.Random(make.seed + 100)
    return tuple(_cel(make, stars, (n + .6) / ENCODE_FPS, rng) for n in range(round(make.life * ENCODE_FPS)))


@dataclass(frozen=True)
class Shell:
    breaks: float  # when, in seconds after midnight
    make: str
    x: int
    y: int
    ramp: Ramp
    level: float = 1.0
    rises: bool = True


OPENING = (
    Shell(0.0, "willow", CENTRE, 420, GOLD, rises=False),  # the fuse goes off
    Shell(1.25, "peony", 226, 250, ROSE), Shell(1.75, "peony", 872, 232, ICE),
    Shell(2.6, "small", 560, 150, ROSE), Shell(3.2, "willow", 420, 236, GOLD),
    Shell(3.75, "peony", 846, 262, ROSE), Shell(4.1, "small", 128, 300, ICE), Shell(5.3, "small", 640, 176, ICE),
)
LOOP_FROM, LOOP_S = 6.0, 9.0
LOOP = (  # at most seven shells are ever alight together, most of them already fading
    Shell(0.0, "peony", 236, 244, ICE), Shell(.7, "small", 900, 210, GOLD), Shell(1.3, "willow", 676, 236, GOLD),
    Shell(2.1, "peony", 228, 286, ROSE), Shell(2.9, "small", 472, 150, ICE), Shell(3.7, "small", 966, 330, ROSE),
    Shell(4.4, "peony", 846, 240, ICE), Shell(5.1, "small", 170, 200, GOLD), Shell(5.8, "willow", 408, 232, GOLD),
    Shell(6.6, "peony", 868, 284, ROSE), Shell(7.4, "small", 620, 146, ICE), Shell(8.2, "small", 116, 332, ROSE),
)
RISE_S = .85
LONGEST_S = max(m.life for m in MAKES.values())


def shells_at(t: float, until: float) -> tuple[Shell, ...]:
    """Every shell in the air at `t`, rising or alight. None is fired after `until`, so a show that ends dies down."""
    first = max(0, math.floor((t - LOOP_FROM - LONGEST_S) / LOOP_S))
    rounds = (Shell(LOOP_FROM + k * LOOP_S + s.breaks, s.make, s.x, s.y, s.ramp, s.level)
              for k in range(first, first + 3) for s in LOOP)
    return tuple(s for s in (*OPENING, *rounds)
                 if s.breaks - RISE_S < t < s.breaks + MAKES[s.make].life and s.breaks - RISE_S <= until)


def distant_at(t: float) -> tuple[Shell, ...]:
    """Before midnight, now and then, somebody across the lake cannot wait."""
    every, spots = 7.0, ((132, 822, ROSE), (968, 838, GOLD), (92, 846, ICE), (1002, 812, ROSE))
    k = math.floor(t / every)
    x, y, ramp = spots[k % len(spots)]
    return (Shell(k * every + 1, "far", x, y, ramp, .8, rises=False),)

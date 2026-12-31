"""One frame of the New Year card. `t` is seconds from midnight: negative counts down, positive celebrates.

A frame depends only on its arguments. The shells are drawn once, when the scene is made, and only added per frame.

Not thread-safe: a scene belongs to one feed and is drawn on one thread at a time.
"""

from __future__ import annotations

import math
from functools import lru_cache, partial

from PIL import Image, ImageChops, ImageFilter

from director.card import ENCODE_FPS
from director.card.event.ease import lerp, smooth
from director.card.event.fonts import ITALIC, REGULAR
from director.card.event.geometry import CENTRE, QUARTER, SHRINK, SIDE
from director.card.event.layer import faded
from director.card.event.lettering import IVORY
from director.card.event.new_year import lettering
from director.card.event.new_year.fireworks import MAKES, RISE_S, Shell, bake, distant_at, shells_at
from director.card.event.new_year.fuse import Embers, Fuse
from director.card.event.new_year.lettering import FUSE_S, FUSE_Y, Words, count_text
from director.card.event.new_year.light import BILINEAR, EMBER, GOLD, add, coloured, orb, scaled
from director.card.event.new_year.night import HORIZON, Night, reflection

STILL_T = 4.27  # the greeting is up and the sky is full
_GREETING, _GREETING_PX, _GREETING_BASE = "Happy New Year", 128, 548
_YEAR_PX, _YEAR_BASE = 452, 890
_VEIL_TOP = 350
_ROCKET_W = 15
_LET_GO_S = .27  # how long a count takes to give way to the next


def _rocket() -> Image.Image:
    """A shell on its way up: a bright head over a tail that thins out."""
    tail = Image.new("L", (_ROCKET_W, 200))
    tail.putdata([round(255 * (1 - y / 200) ** 1.7 * min(1, y / 8)
                        * math.exp(-((x - (_ROCKET_W - 1) / 2) / (3.4 - 2 * y / 200)) ** 2))
                  for y in range(200) for x in range(_ROCKET_W)])
    return tail


def _veil() -> Image.Image:
    """How far a shell is hidden behind the words, so it falls away behind them and never through them. What shows
    instead is the lit night, not black."""
    column = Image.new("L", (1, HORIZON - _VEIL_TOP))
    column.putdata([round(222 * smooth((y + 1) / 190)) for y in range(HORIZON - _VEIL_TOP)])
    return column.resize((SIDE, HORIZON - _VEIL_TOP))


class Scene:
    def __init__(self, year: int, size: int = SIDE) -> None:
        self._size = size
        self._night, self._fuse, self._embers = Night(), Fuse(), Embers()
        self._cels = {name: bake(make) for name, make in MAKES.items()}
        self._rocket = _rocket()
        self._flash = orb(QUARTER * 2, 1.6).convert("P")
        fill = lru_cache(maxsize=8)(lettering.gilt)
        self._greeting = Words(((_GREETING, CENTRE),), ITALIC, _GREETING_PX, _GREETING_BASE, halo=20, fill=fill)
        self._ivory = Image.new("RGB", self._greeting.size, IVORY)
        self._year = Words(((str(year), CENTRE),), REGULAR, _YEAR_PX, _YEAR_BASE, halo=30, fill=fill)
        self._caption = Words(((f"{year} begins in", CENTRE),), ITALIC, 112, 372, halo=20, fill=fill)
        self._caption_fill = Image.new("RGB", self._caption.size, IVORY)
        self._veil = _veil()
        # the last ten numbers are drawn now, so none of those seconds has to; the clock's are drawn as they come
        self._numerals = {n: lettering.numeral_words(n, fill) for n in range(1, FUSE_S + 1)}
        self._clocks = lru_cache(maxsize=4)(partial(lettering.clock_words, fill=fill))

    def frame(self, t: float, until: float = math.inf) -> Image.Image:
        """The card `t` seconds from midnight. No shell is fired after `until`."""
        t = round(t * ENCODE_FPS) / ENCODE_FPS
        light = Image.new("RGB", (QUARTER, QUARTER))  # everything that glows, a quarter of the size
        shells = shells_at(t, until) if t >= 0 else distant_at(t) if t < -FUSE_S else ()
        greeting, year = (smooth((t - .55) / .8), smooth((t - .75) / .9)) if t >= 0 else (0.0, 0.0)
        sharp = self._shells(shells, light, t)
        if 0 <= t < .8:
            flash = coloured(self._flash, EMBER, level=.36 * smooth((t + .1) / .2) * (1 - t / .8) ** 1.5)
            add(light, flash, CENTRE // SHRINK - QUARTER, FUSE_Y // SHRINK - QUARTER)
        self._year.shine(light, .20 * year)
        self._count_shine(light, t)
        wide = self._wide(light)
        sky = ImageChops.add(self._night.sky, wide.resize((SIDE, HORIZON), BILINEAR,
                                                          box=(0, 0, wide.width, wide.height * HORIZON / SIDE)))
        behind = sky.crop((0, _VEIL_TOP, SIDE, HORIZON)) if greeting > 0 and shells else None
        for picture, x, y in sharp:
            add(sky, picture, x, y)
        self._rockets(sky, shells, t)
        if behind is not None:
            sky.paste(behind, (0, _VEIL_TOP), faded(self._veil, greeting))
        self._embers.draw(sky, t, t >= 0, smooth((t - 1.5) / 2) if t >= 0 else .75 * smooth(-t / 1.5))
        if -FUSE_S <= t < .4:
            self._fuse.draw(sky, light, t, 1 - smooth(t / .4))
        self._count(sky, wide, t)
        self._greeting.draw(sky, wide, greeting, self._ivory)
        self._year.draw(sky, wide, year)
        frame = Image.new("RGB", (SIDE, SIDE))
        frame.paste(sky, (0, 0))
        frame.paste(ImageChops.add(self._night.water, reflection(sky, wide, t)), (0, HORIZON))
        return frame if self._size == SIDE else frame.resize((self._size, self._size), Image.Resampling.LANCZOS)

    def still(self) -> Image.Image:
        """The card at its best moment."""
        return self.frame(STILL_T)

    def _shells(self, shells: tuple[Shell, ...], light: Image.Image, t: float) -> list[tuple[Image.Image, int, int]]:
        """What the shells add to the sky, and their light on `light`."""
        out = []
        for s in shells:
            n, cels = round((t - s.breaks) * ENCODE_FPS), self._cels[s.make]
            if not 0 <= n < len(cels):
                continue
            cel, cooled = cels[n], 1.15 * (n / len(cels)) ** 1.6
            out.append((coloured(cel.heat, s.ramp, cooled, s.level), s.x + cel.at[0], s.y + cel.at[1]))
            add(light, coloured(cel.small, s.ramp, cooled, s.level),
                s.x // SHRINK + cel.small_at[0], s.y // SHRINK + cel.small_at[1])
        return out

    def _wide(self, light: Image.Image) -> Image.Image:
        """The light as the air carries it: spread wide, and caught by smoke. An eighth of the size."""
        air = ImageChops.multiply(light, self._night.smoke).reduce(2)
        near = air.filter(ImageFilter.GaussianBlur(4)).point(scaled(.8) * 3)
        far = air.filter(ImageFilter.GaussianBlur(17)).point(scaled(1.9) * 3)
        return ImageChops.add(near, far)

    def _rockets(self, sky: Image.Image, shells: tuple[Shell, ...], t: float) -> None:
        for s in shells:
            if not s.rises or t >= s.breaks:
                continue
            u = (t - s.breaks + RISE_S) / RISE_S
            y = lerp(HORIZON, s.y, 1 - (1 - u) ** 2)
            tail = self._rocket.resize((_ROCKET_W, 30 + round(190 * (1 - u))), BILINEAR).convert("P")  # as long as fast
            streak = coloured(tail, GOLD, level=.95 * smooth(u / .12) * (1 - .35 * u))
            add(sky, streak.crop((0, 0, _ROCKET_W, max(1, min(streak.height, HORIZON - round(y))))),
                s.x - _ROCKET_W // 2, round(y))

    def _count_shine(self, light: Image.Image, t: float) -> None:
        if t >= 0:
            return
        left = math.ceil(-t)
        if left > FUSE_S:
            self._clocks(count_text(t)).shine(light, .32)
        else:
            beat = 1 - (left + t)  # 1 as the numeral arrives, 0 as it goes
            self._numerals[left].shine(light, .26 + .26 * smooth((1 - beat + 1 / ENCODE_FPS) / .2) * beat ** 2)

    def _count(self, sky: Image.Image, wide: Image.Image, t: float) -> None:
        left = math.ceil(-t) if t < 0 else 0
        since = left + t  # seconds since the count last changed
        if left > FUSE_S:
            self._caption.draw(sky, wide, 1 - smooth(1 - (-t - FUSE_S) / .5), self._caption_fill)
            self._clocks(count_text(t)).draw(sky, wide, 1.0)
            return
        if since < _LET_GO_S:  # the last count lets go; at midnight it goes up in the light, so it casts no shade
            u = since / _LET_GO_S
            old = self._numerals[left + 1] if left < FUSE_S else self._clocks(count_text(-(left + 1)))
            old.draw(sky, wide, (1 - u) ** (1.5 if left else 2.5) * .8, scale=1 + .14 * u, shaded=left > 0)
        if left:
            u = smooth((since + 1 / ENCODE_FPS) / _LET_GO_S)
            self._numerals[left].draw(sky, wide, u, scale=lerp(.90, 1.0, u) if u < 1 else 1.0)

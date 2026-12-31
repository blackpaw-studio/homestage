"""The words and numbers: each a shape, the shade behind it, a warm halo and a gilt fill.

Drawing one takes a few milliseconds, so a scene keeps the ones it is using; nothing is kept here.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from director.card.event.ease import clamp
from director.card.event.fonts import ITALIC, REGULAR, load_serif
from director.card.event.geometry import CENTRE, QUARTER, SHRINK, SIDE
from director.card.event.layer import faded
from director.card.event.lettering import _vertical
from director.card.event.new_year.light import BICUBIC, BILINEAR, GOLD, add, coloured, scaled

FUSE_S = 10  # the last seconds are counted one number at a time
FUSE_Y = 492  # their middle, and the ring's
CLOCK_BASE = 792
_CLOCK_W = SIDE - 80  # the widest a clock is drawn: hours make it long
SHADE = (3, 7, 18)  # behind the words
_GILT = ((0, (250, 232, 198)), (.55, (240, 206, 150)), (1, (214, 146, 82)))

Gilt = Callable[[int, tuple[int, int], int], Image.Image]


def gilt(px: int, size: tuple[int, int], base: int) -> Image.Image:
    """The fill of lettering `px` high whose baseline is `base` below the top of a picture of `size`."""
    cap = round(px * .66)
    full = Image.new("RGB", size, _GILT[-1][1])
    full.paste(_GILT[0][1], (0, 0, size[0], base - cap))
    full.paste(_vertical(_GILT, (size[0], cap)), (0, base - cap))
    return full


class Words:
    """A line of lettering."""

    def __init__(self, glyphs: Iterable[tuple[str, float]], face: str, px: int, base: int, halo: float = 26,
                 fill: Gilt = gilt) -> None:
        """`glyphs` are (text, centre x)."""
        font, glyphs = load_serif(face, px), tuple(glyphs)
        pad = round(halo * 2.4)
        left = min(x - font.getlength(s) / 2 for s, x in glyphs) - pad
        right = max(x + font.getlength(s) / 2 for s, x in glyphs) + pad
        top = base - round(px * .74) - pad
        self.xy = math.floor(left), top
        self.size = math.ceil(right - left), round(px * (.74 + (.30 if face == ITALIC else .04))) + 2 * pad
        self.mask = Image.new("L", self.size)
        draw = ImageDraw.Draw(self.mask)
        for s, x in glyphs:
            raised = px * .075 if s == ":" else 0
            draw.text((x - self.xy[0], base - top - raised), s, font=font, fill=255, anchor="ms")
        small = self.mask.resize((self.size[0] // 4, self.size[1] // 4), Image.Resampling.BOX)
        self.shade = small.filter(ImageFilter.GaussianBlur(halo / 7)).resize(self.size, BICUBIC).point(scaled(.95))
        self.halo = small.filter(ImageFilter.GaussianBlur(halo / 4)).convert("P")  # a quarter of the size
        self.gilt = fill(px, self.size, base - top)

    def draw(self, frame: Image.Image, wide: Image.Image, alpha: float, fill: Image.Image | None = None,
             scale: float = 1.0, shaded: bool = True) -> None:
        """`wide` is the light in the air: whatever colour the sky is, the letters take some of it."""
        if alpha <= 0:
            return
        x, y = self.xy
        if fill is None:
            box = tuple(clamp(v / SIDE) * QUARTER / 2 for v in (x, y - 260, x + self.size[0], y + self.size[1] - 200))
            fill = ImageChops.screen(self.gilt, wide.resize(self.size, BILINEAR, box=box))
        mask = self.mask
        if shaded:
            frame.paste(SHADE, (x, y), faded(self.shade, alpha))
        if scale != 1:
            size = round(self.size[0] * scale), round(self.size[1] * scale)
            mask, fill = mask.resize(size, BILINEAR), fill.resize(size, BILINEAR)
            x, y = x - (size[0] - self.size[0]) // 2, y - (size[1] - self.size[1]) // 2
        frame.paste(fill, (x, y), faded(mask, alpha))

    def shine(self, light: Image.Image, level: float) -> None:
        """Put the letters' own glow among the lights."""
        add(light, coloured(self.halo, GOLD, level=level), self.xy[0] // SHRINK, self.xy[1] // SHRINK)


def count_text(t: float) -> str:
    """What the countdown reads `t` seconds from midnight (t < 0): a number for each of the last ten seconds, a clock
    before that."""
    left = math.ceil(-t)
    if left <= FUSE_S:
        return str(left)
    minutes, seconds = divmod(left, 60)
    hours, minutes_past = divmod(minutes, 60)
    return f"{hours}:{minutes_past:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _cells(text: str, face: str, px: int) -> list[float]:
    """A cell for each character, digits all as wide as the widest, so the row stands still as it counts."""
    font = load_serif(face, px)
    digit = max(font.getlength(c) for c in "0123456789")
    return [digit if c.isdigit() else font.getlength(c) * .82 for c in text]


def clock_words(text: str, fill: Gilt) -> Words:
    px = 492 if len(text) <= 4 else 384
    width = sum(_cells(text, REGULAR, px))
    if width > _CLOCK_W:
        px = math.floor(px * _CLOCK_W / width)
    widths = _cells(text, REGULAR, px)
    x, glyphs = CENTRE - sum(widths) / 2, []
    for c, w in zip(text, widths):
        glyphs.append((c, x + w / 2))
        x += w
    return Words(glyphs, REGULAR, px, CLOCK_BASE, fill=fill)


def numeral_words(n: int, fill: Gilt) -> Words:
    px = 800 if n < 10 else 620
    return Words(((str(n), CENTRE),), REGULAR, px, FUSE_Y + round(px * .325), halo=34, fill=fill)

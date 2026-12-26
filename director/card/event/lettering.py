"""The greeting and the name: written on by a passing light, which then keeps crossing the name slowly."""

from __future__ import annotations

import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from director.card.event.ease import lerp, smooth
from director.card.event.geometry import CENTRE, NAME_BASE, SIDE
from director.card.event.layer import Layer, tinted
from director.card.event.text import GREETING, Fitted, fit_line, fit_name, plain

GREETING_TEXT = "Happy Birthday"
IVORY = (255, 241, 214)
SHADE = (5, 16, 24)  # behind the words, so a passing lantern never eats them
_WIDTH = 960
_PAD = 40
_GREETING_GAP = 38  # from the name's capitals to the greeting's baseline
_DIM = ((0, (247, 226, 189)), (.55, (239, 207, 156)), (1, (217, 154, 94)))
_LIT = ((0, (255, 250, 240)), (.6, (255, 240, 208)), (1, (255, 213, 150)))
_SWEEP_W, _SWEEP_EVERY_S = 2400, 11.0
_WRITE_W = 400  # how wide the edge of the light that writes the name is
_WRITTEN_S = 4.4  # by now the name is whole


def _vertical(stops: tuple[tuple[float, tuple[int, int, int]], ...], size: tuple[int, int]) -> Image.Image:
    """Colour stops down the picture, mixed in linear light."""
    def mixed(x: int, y: int, u: float) -> int:
        return round(((x / 255) ** 2.2 * (1 - u) + (y / 255) ** 2.2 * u) ** (1 / 2.2) * 255)

    def at(v: float) -> tuple[int, ...]:
        (a, upper), (b, lower) = next(((p, q) for p, q in zip(stops, stops[1:]) if v <= q[0]), stops[-2:])
        return tuple(mixed(x, y, (v - a) / (b - a)) for x, y in zip(upper, lower))

    column = Image.new("RGB", (1, size[1]))
    column.putdata([at(y / max(1, size[1] - 1)) for y in range(size[1])])
    return column.resize(size, Image.Resampling.NEAREST)


def _strip(values: list[float]) -> Image.Image:
    strip = Image.new("L", (len(values), 1))
    strip.putdata([round(255 * v) for v in values])
    return strip


def _across(strip: Image.Image, x: int, size: tuple[int, int], after: int = 0) -> Image.Image:
    """The part of `strip` from `x` on, stretched over `size`; `after` is what lies beyond its left end."""
    row = Image.new("L", (size[0], 1), 0)
    if x < 0:
        row.paste(after, (0, 0, min(-x, size[0]), 1))
    row.paste(strip, (-x, 0))
    return row.resize(size, Image.Resampling.NEAREST)


def _greeting(name: Fitted) -> Layer:
    """Above the name's capitals, and above whatever rises over an ordinary tall letter."""
    def rise(text: str) -> int:
        return -name.font.getbbox(text, anchor="ls")[1]
    base = NAME_BASE - rise("H") - _GREETING_GAP - max(0, rise(name.text) - rise("l"))
    mask = Image.new("L", (SIDE, 140), 0)
    ImageDraw.Draw(mask).text((CENTRE, 100), GREETING_TEXT, font=fit_line(GREETING_TEXT, GREETING, _WIDTH).font,
                              fill=255, anchor="ms")
    shade = mask.point([v // 2 for v in range(256)]).filter(ImageFilter.GaussianBlur(9))
    return Layer.of(Image.alpha_composite(tinted(shade, SHADE), tinted(mask, IVORY)), (0, base - 100))


class Lettering:
    def __init__(self, name: str) -> None:
        text = plain(name)
        fitted = fit_name(text or "H", _WIDTH)
        x0, top, x1, bottom = fitted.font.getbbox(fitted.text, anchor="ls")
        self._size = size = (round(x1 - x0) + 2 * _PAD, round(bottom - top) + 2 * _PAD)
        self._xy = round(CENTRE - (x0 + x1) / 2 + x0) - _PAD, round(NAME_BASE + top) - _PAD
        self._name = Image.new("L", size, 0)
        if text:  # a name in a script no bundled face has leaves the greeting alone
            pen = _PAD - x0, _PAD - top
            ImageDraw.Draw(self._name).text(pen, fitted.text, font=fitted.font, fill=255, anchor="ls")
        self._shade = self._name.point([v * 150 // 255 for v in range(256)]).filter(ImageFilter.GaussianBlur(13))
        self._dim, self._lit = _vertical(_DIM, size), _vertical(_LIT, size)
        self._sweep = _strip([math.exp(-((i / (_SWEEP_W - 1) * 2 - 1) / .22) ** 2) for i in range(_SWEEP_W)])
        self._edge = _strip([smooth(1 - i / _WRITE_W) for i in range(_WRITE_W)])
        self._greeting = _greeting(fitted)
        self._fill: tuple[tuple[float, float], Image.Image] | None = None

    def draw(self, frame: Image.Image, t: float, light_t: float, focus: float) -> None:
        """`light_t` is the time the light crossing the name is drawn for; `focus` how far the name is lit whole."""
        self._greeting.draw(frame, smooth((t - 1.0) / 1.4))
        name, shade = self._name, self._shade
        if t < _WRITTEN_S:
            edge = lerp(-_WRITE_W - 20, self._size[0] + 60, smooth((t - 1.3) / 2.8))
            written = _across(self._edge, -round(edge), self._size, after=255)
            name, shade = ImageChops.multiply(name, written), ImageChops.multiply(shade, written)
        frame.paste(SHADE, self._xy, shade)
        frame.paste(self._colour(light_t, round(focus * 32) / 32), self._xy, name)

    def _colour(self, t: float, focus: float) -> Image.Image:
        if self._fill is None or self._fill[0] != (t, focus):
            middle = ((t - 2.0) / _SWEEP_EVERY_S) % 1 * (self._size[0] + 1100) - 550
            light = _across(self._sweep, round(_SWEEP_W / 2 - middle), self._size)
            if focus > 0:
                light = light.point([round(v + (255 - v) * .75 * focus) for v in range(256)])
            self._fill = (t, focus), Image.composite(self._lit, self._dim, light)
        return self._fill[1]

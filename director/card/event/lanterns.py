"""Drawing the lanterns: their paper at full size, their light on a canvas a quarter of the size.

A lantern close to the viewer is only a soft blur, so it is drawn with the light and scaled up with it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from functools import lru_cache, partial

from PIL import Image, ImageChops, ImageFilter

from director.card.event.assets import GLOW, LANTERN, load_art
from director.card.event.choreography import LanternPose
from director.card.event.geometry import HORIZON, QUARTER, SHRINK

_HEIGHTS = (12, 18, 26, 38, 54, 78, 112, 160, 230)  # one sprite each, so none is scaled down by much
_NEAR_H = _HEIGHTS[-1]
_NEAR_BLUR, _NEAR_PAD = 9, 30
_NEAR_TINT = (1, .80, .52)  # out of focus, the paper is pure warm light
_LEVELS = 24  # how many strengths light is drawn at
_GLOWS_KEPT = 256  # prepared glows, about 60 kB each
_FAINT = .02  # below this a lantern is not drawn


@lru_cache(maxsize=None)
def _dimmed(step: int, bands: int = 1) -> list[int]:
    return [round(v * step / 40) for v in range(256)] * bands


def _place(sprite: Image.Image, x: float, y: float, scale: float, turn: float,
           size: tuple[int, int]) -> tuple[tuple[int, int, int, int], Image.Image] | None:
    """`sprite` scaled and turned about its middle, which lands on (x, y) to a fraction of a pixel: the box it covers
    on a canvas of `size` and the pixels for it. None when it is off the canvas."""
    w, h = sprite.size
    c, s = math.cos(turn), math.sin(turn)
    reach_x = (abs(w * c) + abs(h * s)) * scale / 2 + 1
    reach_y = (abs(w * s) + abs(h * c)) * scale / 2 + 1
    x0, y0 = max(0, math.floor(x - reach_x)), max(0, math.floor(y - reach_y))
    x1, y1 = min(size[0], math.ceil(x + reach_x)), min(size[1], math.ceil(y + reach_y))
    if x1 <= x0 or y1 <= y0:
        return None
    dx, dy = x0 - x, y0 - y
    back = (c / scale, s / scale, w / 2 + (dx * c + dy * s) / scale,
            -s / scale, c / scale, h / 2 + (dy * c - dx * s) / scale)
    pixels = sprite.transform((x1 - x0, y1 - y0), Image.Transform.AFFINE, back, Image.Resampling.BILINEAR)
    return (x0, y0, x1, y1), pixels


def _screen(canvas: Image.Image, light: Image.Image, xy: tuple[int, int]) -> None:
    """Add `light` to `canvas` at `xy`, as far as it lies on it."""
    x, y = xy
    box = max(x, 0), max(y, 0), min(x + light.width, canvas.width), min(y + light.height, canvas.height)
    if box[2] > box[0] and box[3] > box[1]:
        part = light.crop((box[0] - x, box[1] - y, box[2] - x, box[3] - y))
        canvas.paste(ImageChops.screen(canvas.crop(box), part), box[:2])


class Lanterns:
    def __init__(self) -> None:
        art = load_art(LANTERN)
        self._sprites = tuple(_sprite(art, h) for h in _HEIGHTS)
        self._near = _blurred(art)
        self._glow = lru_cache(maxsize=_GLOWS_KEPT)(partial(_glow, load_art(GLOW)))

    def light(self, poses: Iterable[LanternPose]) -> Image.Image:
        """The light of every lantern on the sky, at a quarter of the size."""
        canvas = Image.new("RGB", (QUARTER, QUARTER))
        for p in poses:
            level = round(p.glow * _LEVELS)
            if level > 0:
                glow = self._glow(max(6, round((p.h * 5.2 + 26) / SHRINK / 3) * 3), level)
                y = p.y + p.h * .18  # from the flame, low in the paper
                _screen(canvas, glow, (round(p.x / SHRINK - glow.width / 2), round(y / SHRINK - glow.height / 2)))
        return canvas

    def with_near(self, light: Image.Image, poses: Iterable[LanternPose]) -> Image.Image:
        """`light` with the blurred lanterns close to the viewer drawn into it."""
        canvas = light.copy()
        for p in poses:
            if p.layer != "near" or p.on <= _FAINT:
                continue
            placed = _place(self._near, p.x / SHRINK, p.y / SHRINK, p.h / _NEAR_H, p.turn, canvas.size)
            if placed is not None:
                box, pixels = placed
                _screen(canvas, pixels.point(_dimmed(round(p.on * 40), 3)), box[:2])
        return canvas

    def draw(self, frame: Image.Image, poses: Iterable[LanternPose]) -> None:
        """Every lantern in focus, over the sky."""
        for p in poses:
            if p.layer == "near" or p.on <= _FAINT or p.y > HORIZON - 2:
                continue
            h, sprite = next((s for s in self._sprites if s[0] >= p.h), self._sprites[-1])
            placed = _place(sprite, p.x, p.y, p.h / h, p.turn, frame.size)
            if placed is not None:
                box, pixels = placed
                mask = pixels.getchannel("X")
                frame.paste(pixels.convert("RGB"), box, mask if p.on > .985 else mask.point(_dimmed(round(p.on * 40))))


def _glow(art: Image.Image, side: int, level: int) -> Image.Image:
    small = art.resize((side, side), Image.Resampling.BILINEAR, reducing_gap=2.0)
    return small.point([round(v * level / _LEVELS) for v in range(256)] * 3)


def _sprite(art: Image.Image, h: int) -> tuple[int, Image.Image]:
    """The lantern `h` tall with a clear margin. RGBX, its mask in X: Pillow scales that as four plain bands, where
    RGBA would be multiplied out and back on every draw."""
    size = round(h * .80), h
    r, g, b, a = art.split()
    rgb = Image.merge("RGB", (r, g, b)).resize(size, Image.Resampling.LANCZOS)
    mask = Image.new("L", (size[0] + 4, h + 4), 0)
    mask.paste(a.resize(size, Image.Resampling.LANCZOS), (2, 2))
    padded = rgb.resize(mask.size)  # colour under the margin too, so an edge never darkens
    padded.paste(rgb, (2, 2))
    return h, Image.merge("RGBX", (*padded.split(), mask))


def _blurred(art: Image.Image) -> Image.Image:
    """The lantern out of focus, at a quarter of the size."""
    size = round(_NEAR_H * .80), _NEAR_H
    wide = Image.new("RGB", (size[0] + 2 * _NEAR_PAD, size[1] + 2 * _NEAR_PAD))
    small = art.resize(size, Image.Resampling.LANCZOS)
    wide.paste(small.convert("RGB"), (_NEAR_PAD, _NEAR_PAD), small.getchannel("A"))
    tint = [round(v * k) for k in _NEAR_TINT for v in range(256)]
    soft = wide.filter(ImageFilter.GaussianBlur(_NEAR_BLUR)).point(tint)
    return soft.resize((round(soft.width / SHRINK), round(soft.height / SHRINK)), Image.Resampling.BOX)

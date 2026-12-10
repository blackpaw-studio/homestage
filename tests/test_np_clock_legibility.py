"""The clock stays readable over bright or busy artwork that bleeds under it."""

from __future__ import annotations

from dataclasses import replace

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from director.card.layout import Text
from director.card.np_layout import FRAME, layout_now_playing
from director.card.np_render import NowPlayingRenderer, metrics, paint
from tests.np_scenes import DEVICE, NOW, SIZE, TV, TZ

MIN_CONTRAST = 3.0  # WCAG's floor for large text: glyph luminance vs its surroundings
RING_PX = 14  # how far around each glyph counts as "immediately around"


def poster(kind: str, size=(800, 1200)) -> Image.Image:
    if kind == "bright":
        return Image.new("RGB", size, (250, 250, 252))
    art = Image.new("RGB", size, (30, 70, 160))
    draw = ImageDraw.Draw(art)
    for x in range(0, size[0], 80):  # big white lettering-like blocks right behind the clock
        draw.rectangle((x + 8, 60, x + 64, 330), fill=(245, 247, 250))
    return art


def lum(rgb) -> float:
    def lin(c: int) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def mean_lum(image: Image.Image, mask: Image.Image) -> float:
    px, m = image.load(), mask.load()
    vals = [lum(px[x, y]) for y in range(image.height) for x in range(image.width) if m[x, y]]
    return sum(vals) / len(vals)


@pytest.mark.parametrize("kind", ["white-title", "bright"])
def test_the_clock_contrasts_with_the_art_right_around_its_glyphs(kind: str) -> None:
    art = poster("bright" if kind == "bright" else "title")
    renderer = NowPlayingRenderer(SIZE, TZ)
    result = renderer.render(TV, NOW, artwork=art, device=DEVICE)
    ops = layout_now_playing(result.content, *metrics(2 * SIZE / FRAME))
    clock = next(op for op in ops.static if isinstance(op, Text) and op.s == result.content.now)
    without = replace(ops, static=tuple(op for op in ops.static if op is not clock))
    with_clock = paint(ops, art, SIZE)
    base = paint(without, art, SIZE)
    # glyph pixels: where drawing the clock changed the frame a lot (halo or not, the glyph pixels are brightest there)
    top = (0, 0, SIZE, 200)
    diff = ImageChops.difference(with_clock, base).crop(top).convert("L")
    glyph = diff.point(lambda v: 255 if v > 40 else 0)
    # require glyphs to be near the clock colour, not a halo's darkening
    near = with_clock.crop(top).convert("L").point(lambda v: 255 if v >= 220 else 0)
    glyph = ImageChops.multiply(glyph, near)
    assert glyph.getbbox() is not None
    ring = glyph.filter(ImageFilter.MaxFilter(2 * RING_PX + 1))
    ring = ImageChops.subtract(ring, glyph.filter(ImageFilter.MaxFilter(5)))
    contrast = (lum((243, 243, 243)) + 0.05) / (mean_lum(with_clock.crop(top), ring) + 0.05)
    assert contrast >= MIN_CONTRAST, contrast

"""The Now Playing card's app icon: the monogram fallback, the glow colour, and how an icon is painted."""

from __future__ import annotations

import colorsys
import hashlib

import pytest
from PIL import Image

from director.card.np_icon import MONO_HUES, glow_color, monogram, monogram_glyph, paint_icon


def hue_of(rgb: tuple[int, int, int]) -> float:
    return colorsys.rgb_to_hls(*(c / 255 for c in rgb))[0]


def hex_rgb(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


@pytest.mark.parametrize(("name", "bundle", "glyph"), [
    ("Example+", "com.example.player", "E"),
    ("+ber", "com.example.player", "B"),
    ("9 Network", "com.example.nine", "9"),
    ("", "com.example.player", "P"),
    ("+++", "com.example.player", "P"),
    (None, "com.example.-x", "X"),
    (None, None, "?"),
    ("", "", "?"),
])
def test_the_monogram_glyph_is_the_names_first_alphanumeric_else_the_bundles_last_part(name, bundle, glyph):
    assert monogram_glyph(name, bundle) == glyph


def test_the_monogram_hue_is_fixed_by_the_bundle_id():
    bundle = "com.example.player"
    expected = MONO_HUES[int(hashlib.sha1(bundle.encode()).hexdigest(), 16) % len(MONO_HUES)]
    icon = monogram("Example+", bundle)
    assert icon.size == (1024, 1024) and icon.mode == "RGB"
    corner = icon.getpixel((40, 512))  # the gradient, away from the glyph
    assert abs(hue_of(corner) - hue_of(hex_rgb(expected))) < 0.02
    assert monogram("Example+", bundle) is icon  # cached: the same object, so the card's layer cache holds
    other = next(b for b in (f"com.example.app{i}" for i in range(50))
                 if MONO_HUES[int(hashlib.sha1(b.encode()).hexdigest(), 16) % 8] != expected)
    assert abs(hue_of(monogram("Example+", other).getpixel((40, 512))) - hue_of(corner)) > 0.02


def test_the_glow_takes_the_icons_hue_and_a_grey_icon_gives_a_neutral_glow():
    blue = Image.new("RGB", (512, 512), (40, 60, 200))
    r, g, b = hex_rgb(glow_color(blue))
    assert abs(hue_of((r, g, b)) - hue_of((40, 60, 200))) < 0.02 and b > r and b > g
    assert colorsys.rgb_to_hls(r / 255, g / 255, b / 255)[1] == pytest.approx(0.24, abs=0.01)
    grey = hex_rgb(glow_color(Image.new("RGB", (512, 512), (128, 128, 128))))
    assert grey[0] == grey[1] == grey[2]


def test_an_icon_is_painted_inside_its_rounded_square_with_a_hairline():
    canvas = Image.new("RGB", (400, 400), (10, 10, 12))
    paint_icon(canvas, Image.new("RGB", (512, 512), (200, 40, 40)), 50, 50, 136, 2.0)  # frame px, scale 2
    assert canvas.getpixel((50 * 2 + 136, 50 * 2 + 136)) == (200, 40, 40)  # the middle
    assert canvas.getpixel((50 * 2 + 1, 50 * 2 + 1)) == (10, 10, 12)  # a rounded-off corner
    edge = canvas.getpixel((50 * 2 + 136, 50 * 2))  # the top edge's hairline lightens the icon
    assert edge[1] > 40 and edge[0] > 200
    assert canvas.getpixel((50 * 2 + 136, 50 * 2 - 2)) == (10, 10, 12)  # nothing outside the square

"""The Now Playing card's app icon painter and the no-art glow.

Constants are the v3 mockup's (docs/design/np-v3/mock.py). Only real icons are drawn (an upload, the
App Store's, ...): an app without one shows its name alone, over a neutral glow. The glow takes its
hue from the real icon shown: a grey icon gives a neutral glow.
"""

from __future__ import annotations

import colorsys
import math
from functools import lru_cache

from PIL import Image, ImageDraw

from director.card.layout import js_round
from director.card.render import _rgb, rounded_mask

ICON_R = 0.2237  # Apple's icon corner, as a share of the side
HAIRLINE_ALPHA = 38  # a white hairline keeps a dark icon's edge on a dark wash
GLOW_LIGHTNESS, GLOW_SATURATION = 0.24, 0.5
GLOW_CX, GLOW_CY, GLOW_RADIUS, GLOW_ALPHA, GLOW_FALLOFF = 0.18, 0.30, 1.05, 0.95, 1.6
GLOW_STEPS = 256  # the mask is computed at 256 × 256 and stretched to the frame


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)


def glow_color(icon: Image.Image) -> str:
    """The icon's mean hue at the glow's lightness, saturation capped."""
    r, g, b = icon.convert("RGB").resize((1, 1), Image.LANCZOS).getpixel((0, 0))
    h, _, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    return _hex(colorsys.hls_to_rgb(h, GLOW_LIGHTNESS, min(s, GLOW_SATURATION)))


@lru_cache(maxsize=4)
def _glow_mask(size: tuple[int, int]) -> Image.Image:
    n = GLOW_STEPS
    cx, cy, radius = GLOW_CX * n, GLOW_CY * n, GLOW_RADIUS * n
    mask = Image.new("L", (n, n))
    mask.putdata([round(255 * GLOW_ALPHA * max(0.0, 1 - math.hypot(x - cx, y - cy) / radius) ** GLOW_FALLOFF)
                  for y in range(n) for x in range(n)])
    return mask.resize(size, Image.BICUBIC)


def paint_glow(canvas: Image.Image, color: str) -> None:
    """No artwork: the icon's colour as a soft light from behind the icon, falling to the background."""
    canvas.paste(_rgb(color), (0, 0, *canvas.size), _glow_mask(canvas.size))


def paint_icon(canvas: Image.Image, icon: Image.Image, x: float, y: float, side: float, k: float) -> None:
    """`icon` in a rounded square at frame px (x, y, side), painted at scale `k`, with a hairline."""
    px, py, s = js_round(x * k), js_round(y * k), js_round(side * k)
    radius = ICON_R * side * k
    canvas.paste(icon.convert("RGB").resize((s, s), Image.LANCZOS), (px, py), rounded_mask((s, s), radius))
    ring = Image.new("L", (s, s), 0)
    ImageDraw.Draw(ring).rounded_rectangle([0, 0, s - 1, s - 1], radius=radius, outline=HAIRLINE_ALPHA,
                                           width=max(1, js_round(k)))
    canvas.paste((255, 255, 255), (px, py), ring)

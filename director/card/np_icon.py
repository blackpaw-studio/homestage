"""The Now Playing card's app icon: the monogram fallback, the no-art glow, and the icon painter.

Constants are the v3 mockup's (docs/design/np-v3/mock.py). The monogram is the app's initial on a
vertical gradient whose hue is fixed by the bundle id (sha1 mod 8), so an app without an icon is
still recognisable and tints its card the same way every time. The glow takes its hue from
whichever icon is shown: a grey icon gives a neutral glow.
"""

from __future__ import annotations

import colorsys
import hashlib
import math
from functools import lru_cache

from PIL import Image, ImageDraw

from director.card.fonts import load_font
from director.card.layout import js_round
from director.card.render import _rgb, rounded_mask

ICON_R = 0.2237  # Apple's icon corner, as a share of the side
HAIRLINE_ALPHA = 38  # a white hairline keeps a dark icon's edge on a dark wash
MONO_SIDE, MONO_GLYPH_PX, MONO_WEIGHT = 1024, 540, 600
MONO_HUES = ("#5e5ce6", "#0a84ff", "#30b0c7", "#30d158", "#ff9f0a", "#ff6b4a", "#ff375f", "#bf5af2")
MONO_TOP_LIGHTER, MONO_TOP_MAX = 0.08, 0.62
MONO_BOTTOM_DARKER, MONO_BOTTOM_MIN = 0.14, 0.30
GRADIENT_STEPS = 256
GLOW_LIGHTNESS, GLOW_SATURATION = 0.24, 0.5
GLOW_CX, GLOW_CY, GLOW_RADIUS, GLOW_ALPHA, GLOW_FALLOFF = 0.18, 0.30, 1.05, 0.95, 1.6
GLOW_STEPS = 256  # the mask is computed at 256 × 256 and stretched to the frame


def monogram_glyph(name: str | None, bundle_id: str | None) -> str:
    """The name's first letter or digit, else the bundle id's last part's, else '?'."""
    last = (bundle_id or "").rsplit(".", 1)[-1]
    return next((ch for ch in (name or "") + "\0" + last if ch.isalnum()), "?").upper()


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)


def _vgrad(size: tuple[int, int], top: str, bottom: str) -> Image.Image:
    a, b = _rgb(top), _rgb(bottom)
    col = Image.new("RGB", (1, GRADIENT_STEPS))
    last = GRADIENT_STEPS - 1
    col.putdata([tuple(round(a[c] + (b[c] - a[c]) * y / last) for c in range(3)) for y in range(GRADIENT_STEPS)])
    return col.resize(size, Image.BICUBIC)


def monogram_hue(bundle_id: str | None) -> str:
    return MONO_HUES[int(hashlib.sha1((bundle_id or "").encode()).hexdigest(), 16) % len(MONO_HUES)]


@lru_cache(maxsize=16)
def monogram(name: str | None, bundle_id: str | None) -> Image.Image:
    """A 1024 px square icon (the card rounds it). Cached: callers must not modify it."""
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in _rgb(monogram_hue(bundle_id))))
    top = colorsys.hls_to_rgb(h, min(MONO_TOP_MAX, l + MONO_TOP_LIGHTER), s)
    bottom = colorsys.hls_to_rgb(h, max(MONO_BOTTOM_MIN, l - MONO_BOTTOM_DARKER), s)
    icon = _vgrad((MONO_SIDE, MONO_SIDE), _hex(top), _hex(bottom))
    ImageDraw.Draw(icon).text((MONO_SIDE / 2, MONO_SIDE / 2), monogram_glyph(name, bundle_id),
                              font=load_font(MONO_WEIGHT, MONO_GLYPH_PX), fill=(255, 255, 255), anchor="mm")
    return icon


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

"""Drawing primitives for the island: text, rounded rectangles, discs, polygons and round-capped polylines.

Everything is in frame pixels (1088 wide). `mask` draws a group at SS× into an L mask covering a band of the frame,
scaled by `k` (the frame's width over FRAME), and downsamples with Lanczos; `paint` composites each colour group
onto an RGBA band with straight alpha, so the same code serves an opaque card and a stream overlay.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from PIL import Image, ImageDraw

from director.card.fonts import load_font

SS = 2


@dataclass(frozen=True)
class T:  # text
    x: float
    base: float
    px: float
    weight: int
    color: str
    s: str
    anchor: str = "ls"
    alpha: float = 1.0
    z: int = 1


@dataclass(frozen=True)
class R:  # rounded rect
    x: float
    y: float
    w: float
    h: float
    r: float
    color: str
    alpha: float = 1.0
    z: int = 0


@dataclass(frozen=True)
class D:  # disc
    cx: float
    cy: float
    d: float
    color: str
    alpha: float = 1.0
    z: int = 0


@dataclass(frozen=True)
class P:  # polygon
    pts: tuple[tuple[float, float], ...]
    color: str
    alpha: float = 1.0
    z: int = 2


@dataclass(frozen=True)
class L:  # polyline with round joins and caps
    pts: tuple[tuple[float, float], ...]
    width: float
    color: str
    alpha: float = 1.0
    z: int = 2


Prim = T | R | D | P | L


def rgb(hex_color: str) -> tuple[int, int, int]:
    return int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)


def _draw(draw: ImageDraw.ImageDraw, p: Prim, k: float) -> None:
    s = k * SS
    if isinstance(p, T):
        draw.text((p.x * s, p.base * s), p.s, font=load_font(p.weight, round(p.px * s)), fill=255, anchor=p.anchor)
    elif isinstance(p, R):
        draw.rounded_rectangle((p.x * s, p.y * s, (p.x + p.w) * s - 1, (p.y + p.h) * s - 1), radius=p.r * s, fill=255)
    elif isinstance(p, D):
        r = p.d * s / 2
        draw.ellipse((p.cx * s - r, p.cy * s - r, p.cx * s + r, p.cy * s + r), fill=255)
    elif isinstance(p, L):
        pts = [(x * s, y * s) for x, y in p.pts]
        w = round(p.width * s)
        draw.line(pts, fill=255, width=w, joint="curve")
        for x, y in (pts[0], pts[-1]):
            draw.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=255)
    else:
        draw.polygon([(x * s, y * s) for x, y in p.pts], fill=255)


def mask(prims: Iterable[Prim], size: tuple[int, int], k: float = 1.0) -> Image.Image:
    """The union of `prims` as an L mask of `size` (pixels), at scale `k`."""
    big = Image.new("L", (size[0] * SS, size[1] * SS), 0)
    draw = ImageDraw.Draw(big)
    for p in prims:
        _draw(draw, p, k)
    return big.resize(size, Image.LANCZOS)


def layer_of(color: tuple[int, int, int], alpha: Image.Image, opacity: float = 1.0) -> Image.Image:
    layer = Image.new("RGBA", alpha.size, (*color, 0))
    layer.putalpha(alpha.point(lambda v: round(v * opacity)) if opacity < 1 else alpha)
    return layer


def paint(band: Image.Image, prims: Sequence[Prim], k: float = 1.0) -> None:
    """Composite `prims` onto the RGBA `band` in place, grouped by (z, colour, opacity) and in z order."""
    groups: dict[tuple[int, str, float], list[Prim]] = {}
    for p in prims:
        groups.setdefault((p.z, p.color, p.alpha), []).append(p)
    for (_, color, alpha), group in sorted(groups.items(), key=lambda kv: kv[0][0]):
        band.alpha_composite(layer_of(rgb(color), mask(group, band.size, k), alpha))

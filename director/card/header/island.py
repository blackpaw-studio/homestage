"""The island: an opaque black capsule beside the clock, with a key line tinted to its content.

`Geometry` is where the capsule sits; a template turns an activity into `Content` inside it; `IslandPose` is the
capsule plus its content, ready to paint. Everything is hashable so a painted island can be cached per pose.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageChops

from director.card.header.shapes import P, Prim, layer_of, mask, paint, rgb
from director.card.header.tokens import (
    BODY, DESCENDER, FRAME, ISLAND_FILL, ISLAND_H, ISLAND_TOP, KEYLINE, LINE_GAP, MARGIN, TITLE,
)
from director.card.header.type import cap

KEYLINE_ALPHA = 0.22


@dataclass(frozen=True)
class Geometry:
    """The capsule's span. `x0` is the clock slot's end + GAP, or the margin with no clock beside it."""

    x0: float
    x1: float = FRAME - MARGIN
    top: float = ISLAND_TOP
    h: float = ISLAND_H

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def cy(self) -> float:
        return self.top + self.h / 2

    def lines(self) -> tuple[float, float]:
        """Baselines of a title over a body line: the ink block, cap top to the body's descender, centred."""
        block = cap(TITLE) + LINE_GAP + cap(BODY) + DESCENDER * BODY
        b1 = self.cy - block / 2 + cap(TITLE)
        return b1, b1 + LINE_GAP + cap(BODY)


@dataclass(frozen=True)
class Content:
    """What a template draws inside the capsule. `keyline` tints the 2 px line inside its edge."""

    prims: tuple[Prim, ...]
    keyline: str
    keyline_alpha: float = KEYLINE_ALPHA


@dataclass(frozen=True)
class Layer:
    """Content seen through the capsule: at `alpha`, shifted `dx` px from where its template laid it out."""

    content: Content
    alpha: float = 1.0
    dx: float = 0.0


@dataclass(frozen=True)
class IslandPose:
    """The capsule and what shows in it. `content` is drawn at `alpha` over the `below` layers (a cross-fade's
    outgoing content, bottom first); `key` is the activity's id, so a motion knows when the activity changed.
    Everything beyond `geometry` and `content` is for motion and is the rest value (a lone, opaque, unshifted
    content) while the island sits still."""

    geometry: Geometry
    content: Content
    key: str | None = None
    alpha: float = 1.0
    dx: float = 0.0
    below: tuple[Layer, ...] = ()

    @property
    def layers(self) -> tuple[Layer, ...]:
        return (*self.below, Layer(self.content, self.alpha, self.dx))

    @property
    def at_rest(self) -> bool:
        return self.alpha == 1.0 and self.dx == 0.0 and not self.below


def outline(geo: Geometry, steps: int = 48) -> tuple[tuple[float, float], ...]:
    """The capsule's outline, clockwise from the top of the right end."""
    x0, x1, r, cy = geo.x0, geo.x1, geo.h / 2, geo.cy
    arc = [math.pi * (i / steps - 0.5) for i in range(steps + 1)]  # top → bottom round the right end
    return tuple([(x1 - r + r * math.cos(t), cy + r * math.sin(t)) for t in arc]
                 + [(x0 + r - r * math.cos(t), cy - r * math.sin(t)) for t in arc])


def shape(geo: Geometry) -> P:
    return P(outline(geo), ISLAND_FILL, z=0)


def _inset(geo: Geometry, by: float) -> Geometry:
    return Geometry(geo.x0 + by, geo.x1 - by, geo.top + by, geo.h - 2 * by)


@lru_cache(maxsize=8)
def _ink(content: Content, size: tuple[int, int]) -> Image.Image:
    """The content's prims as one RGBA layer over the band. Never modified."""
    ink = Image.new("RGBA", size, (0, 0, 0, 0))
    paint(ink, content.prims, size[0] / FRAME)
    return ink


def _through(layer: Layer, capsule: Image.Image, line: Image.Image, k: float) -> Image.Image:
    """One content layer as the capsule shows it: its key line, and its ink shifted, clipped to the capsule and
    faded."""
    out = layer_of(rgb(layer.content.keyline), line, layer.content.keyline_alpha * layer.alpha)
    ink = _ink(layer.content, capsule.size)
    if layer.dx:
        moved = Image.new("RGBA", ink.size, (0, 0, 0, 0))
        moved.paste(ink, (round(layer.dx * k), 0))
        ink = moved
    visible = ImageChops.multiply(ink.getchannel("A"), capsule).point(lambda v: round(v * layer.alpha))
    ink = ink.copy()
    ink.putalpha(visible)
    out.alpha_composite(ink)
    return out


def island_layer(pose: IslandPose, size: tuple[int, int]) -> Image.Image:
    """The island as an RGBA layer over a band of `size`: the black capsule, its key line, then the content.
    A moving island (a layer that is faded, shifted or stacked) is clipped to the capsule as it grows."""
    k = size[0] / FRAME
    geo, content = pose.geometry, pose.content
    capsule = mask([shape(geo)], size, k)
    line = ImageChops.subtract(capsule, mask([shape(_inset(geo, KEYLINE))], size, k))
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.alpha_composite(layer_of(rgb(ISLAND_FILL), capsule))
    if pose.at_rest:
        layer.alpha_composite(layer_of(rgb(content.keyline), line, content.keyline_alpha))
        paint(layer, content.prims, k)
        return layer
    for lay in pose.layers:
        if lay.alpha > 0:
            layer.alpha_composite(_through(lay, capsule, line, k))
    return layer

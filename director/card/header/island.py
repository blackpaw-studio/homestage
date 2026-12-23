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

    @property
    def beside_clock(self) -> bool:
        """Whether the clock sits at the margin to the island's left (without one the island starts there)."""
        return self.x0 > MARGIN

    def lines(self, title: float = TITLE, body: float = BODY) -> tuple[float, float]:
        """Baselines of a title over a body line (at `title` and `body` px): the ink block, cap top to the body's
        descender, centred."""
        block = cap(title) + LINE_GAP + cap(body) + DESCENDER * body
        b1 = self.cy - block / 2 + cap(title)
        return b1, b1 + LINE_GAP + cap(body)


@dataclass(frozen=True)
class Wash:
    """A wash of `color` at one end of the capsule, `strength` opaque at the end and fading out by `reach` of the
    capsule's width (a team's colour behind its crest and score)."""

    color: str
    end: str  # "left" or "right"
    strength: float = 0.34
    reach: float = 0.42


@dataclass(frozen=True)
class Content:
    """What a template draws inside the capsule. `keyline` tints the 2 px line inside its edge; washes go under
    everything else."""

    prims: tuple[Prim, ...]
    keyline: str
    keyline_alpha: float = KEYLINE_ALPHA
    washes: tuple[Wash, ...] = ()


@dataclass(frozen=True)
class Layer:
    """Content seen through the capsule: at `alpha`, shifted (`dx`, `dy`) px from where its template laid it out,
    its key line weighted by `line` on top of that."""

    content: Content
    alpha: float = 1.0
    dx: float = 0.0
    dy: float = 0.0
    line: float = 1.0


@dataclass(frozen=True)
class IslandPose:
    """The capsule and what shows in it. `content` is drawn at `alpha` over the `below` layers (a motion's outgoing
    content, bottom first); `key` is the activity's id, so a motion knows when the activity changed, and `turn` which
    of its items is on show (a weather alert; None where there is only one), so it knows when that did.
    `capsule` is the opacity of the whole island (fill, key line, washes and content): 1 unless it is on its way out.
    Everything beyond `geometry`, `content`, `key` and `turn` is for motion and is the rest value (a lone, opaque,
    unshifted content) while the island sits still."""

    geometry: Geometry
    content: Content
    key: str | None = None
    alpha: float = 1.0
    dx: float = 0.0
    below: tuple[Layer, ...] = ()
    capsule: float = 1.0
    dy: float = 0.0
    line: float = 1.0
    turn: str | None = None

    @property
    def layers(self) -> tuple[Layer, ...]:
        return (*self.below, Layer(self.content, self.alpha, self.dx, self.dy, self.line))

    @property
    def at_rest(self) -> bool:
        unshifted = self.dx == 0.0 and self.dy == 0.0
        return self.alpha == 1.0 and self.line == 1.0 and unshifted and not self.below and self.capsule == 1.0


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


_WASH_FALLOFF = 1.6  # the ramp's exponent: a wash is densest at the end and thins quickly


def _wash(geo: Geometry, wash: Wash, capsule: Image.Image, k: float) -> Image.Image:
    """One wash as an RGBA layer clipped to the capsule."""
    x0, x1 = geo.x0 * k, geo.x1 * k
    reach = (x1 - x0) * wash.reach
    row = Image.new("L", (capsule.width, 1))
    row.putdata([round(255 * wash.strength * max(0.0, 1 - max(
        (x + 0.5 - x0) if wash.end == "left" else (x1 - x - 0.5), 0.0) / reach) ** _WASH_FALLOFF)
        for x in range(capsule.width)])
    return layer_of(rgb(wash.color), ImageChops.multiply(row.resize(capsule.size), capsule))


def _washes(geo: Geometry, content: Content, capsule: Image.Image, k: float, alpha: float = 1.0) -> Image.Image:
    out = Image.new("RGBA", capsule.size, (0, 0, 0, 0))
    for wash in content.washes:
        layer = _wash(geo, wash, capsule, k)
        if alpha < 1:
            layer.putalpha(layer.getchannel("A").point(lambda v: round(v * alpha)))
        out.alpha_composite(layer)
    return out


def _through(layer: Layer, capsule: Image.Image, line: Image.Image, k: float, geo: Geometry) -> Image.Image:
    """One content layer as the capsule shows it: its washes, its key line, and its ink shifted, clipped to the
    capsule and faded."""
    out = _washes(geo, layer.content, capsule, k, layer.alpha)
    weight = layer.content.keyline_alpha * layer.alpha * layer.line
    out.alpha_composite(layer_of(rgb(layer.content.keyline), line, weight))
    ink = _ink(layer.content, capsule.size)
    if layer.dx or layer.dy:
        moved = Image.new("RGBA", ink.size, (0, 0, 0, 0))
        moved.paste(ink, (round(layer.dx * k), round(layer.dy * k)))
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
        layer.alpha_composite(_washes(geo, content, capsule, k))
        layer.alpha_composite(layer_of(rgb(content.keyline), line, content.keyline_alpha))
        paint(layer, content.prims, k)
        return layer
    for lay in pose.layers:
        if lay.alpha > 0:
            layer.alpha_composite(_through(lay, capsule, line, k, geo))
    if pose.capsule < 1.0:  # on its way out: the whole island fades, not only what is in it
        layer.putalpha(layer.getchannel("A").point(lambda v: round(v * max(0.0, pose.capsule))))
    return layer

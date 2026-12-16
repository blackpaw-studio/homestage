"""Paints the header over a finished frame: the clock's soft halo, then its glyphs.

Glyphs are drawn at SS× into an L mask covering the header band only, downsampled with Lanczos and composited with
straight alpha, so the same painter serves an opaque RGB card and a stream overlay's RGBA frame. The island, when
there is one, goes over the clock's halo; with two at once the compact goes under the primary, so the circle it grows
from hides under the primary's end cap.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from director.card.fonts import load_font
from director.card.header.clock import ClockPose, clock_glyphs
from director.card.header.island import IslandPose, island_layer
from director.card.header.tokens import CLOCK_HALO, FRAME, ISLAND_H, ISLAND_TOP, LABEL, RESERVE
from director.card.header.type import Glyph

SS = 2
# At the bottom the island's lower edge sits ISLAND_TOP above the video's bottom edge, as its upper edge does below
# the top: the band is lifted by that margin less the gap it keeps under the island (RESERVE - island bottom).
BOTTOM_LIFT = ISLAND_TOP - (RESERVE - (ISLAND_TOP + ISLAND_H))
HALO_BLUR, HALO_ALPHA = CLOCK_HALO


@dataclass(frozen=True)
class HeaderPose:
    """Where everything in the header is right now. `clock` None draws no clock, `island` None no island, and
    `compact` None no compact pill beside it."""

    clock: ClockPose | None
    island: IslandPose | None = None
    compact: IslandPose | None = None


def _rgb(hex_color: str) -> tuple[int, int, int]:
    return int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)


def _glyph_mask(glyphs: Sequence[Glyph], size: tuple[int, int], k: float) -> Image.Image:
    big = Image.new("L", (size[0] * SS, size[1] * SS), 0)
    draw = ImageDraw.Draw(big)
    for g in glyphs:
        draw.text((g.x * k * SS, g.base * k * SS), g.char, font=load_font(g.weight, round(g.px * k * SS)), fill=255,
                  anchor="ms")
    return big.resize(size, Image.LANCZOS)


def _layer(color: tuple[int, int, int], alpha: Image.Image) -> Image.Image:
    layer = Image.new("RGBA", alpha.size, (*color, 0))
    layer.putalpha(alpha)
    return layer


def ink_mask(pose: HeaderPose, size: tuple[int, int]) -> Image.Image:
    """The header's glyphs as an L mask of `size` (the frame's top band), 255 where a glyph is drawn."""
    if pose.clock is None:
        return Image.new("L", size, 0)
    return _glyph_mask(clock_glyphs(pose.clock), size, size[0] / FRAME)


@lru_cache(maxsize=16)
def _overlay(clock: ClockPose, size: tuple[int, int]) -> Image.Image:
    """The clock's halo and glyphs as one RGBA layer over the header band. It changes once a minute, not once a
    frame, so it is built once per (clock, size) and only composited after that. Never modified."""
    k = size[0] / FRAME
    glyphs = _glyph_mask(clock_glyphs(clock), size, k)
    halo = glyphs.filter(ImageFilter.GaussianBlur(HALO_BLUR * k)).point(lambda v: round(v * HALO_ALPHA))
    layer = _layer((0, 0, 0), halo)
    layer.alpha_composite(_layer(_rgb(LABEL), glyphs))
    return layer


@lru_cache(maxsize=8)
def _island(island: IslandPose, size: tuple[int, int]) -> Image.Image:
    """The island as one RGBA layer over the header band. It changes when its activity does, so it is built once
    per (island, size). Never modified."""
    return island_layer(island, size)


def paint_header(base: Image.Image, pose: HeaderPose, position: str = "top") -> Image.Image:
    """`base` with the header over its top RESERVE rows (scaled to the frame's width), or, for "bottom", over the
    last RESERVE rows of the width-square video region. Returns a new image.

    The band keeps its own layout either way, only where it is cropped and pasted changes: at the bottom the island
    ends ISLAND_TOP above the video's bottom edge, mirroring its margin at the top. Bottom is measured
    against the video square (`base.width` rows), not `base.height`: an overlay canvas carries its panel below the
    video, and the remuxer crops that away."""
    if pose.clock is None and pose.island is None and pose.compact is None:
        return base.copy()
    size = (base.width, min(base.height, round(RESERVE * base.width / FRAME)))
    y0 = 0 if position == "top" else max(0, min(base.height, base.width) - size[1] - round(BOTTOM_LIFT * base.width / FRAME))
    band = base.crop((0, y0, size[0], y0 + size[1])).convert("RGBA")
    if pose.clock is not None:
        band.alpha_composite(_overlay(pose.clock, size))
    if pose.compact is not None:
        band.alpha_composite(_island(pose.compact, size))
    if pose.island is not None:
        band.alpha_composite(_island(pose.island, size))
    out = base.copy()
    out.paste(band.convert(base.mode), (0, y0))
    return out

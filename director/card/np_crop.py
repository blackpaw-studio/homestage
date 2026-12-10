"""Where the Now Playing card places artwork so it covers its box: scaled to fill, overflow cropped."""

from __future__ import annotations

from typing import NamedTuple

PORTRAIT_TOP_BIAS = 0.25  # share of a portrait image's vertical overflow cropped from the top; posters keep titles and faces up high
CENTRED = 0.5


class Cover(NamedTuple):
    """The source scaled to `width` × `height`; the box is its `width`-wide window at (x, y)."""
    width: int
    height: int
    x: int
    y: int


def cover_placement(src_w: int, src_h: int, w: int, h: int, top_bias: float = CENTRED) -> Cover:
    """Scale the source to cover w × h with its aspect kept; crop the overflow evenly across, and
    with `top_bias` of the vertical overflow above the box (0.5 is centred)."""
    k = max(w / src_w, h / src_h)
    sw, sh = max(w, round(src_w * k)), max(h, round(src_h * k))
    return Cover(sw, sh, (sw - w) // 2, int((sh - h) * top_bias))

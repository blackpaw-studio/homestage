"""The pair forms the templates share: a compact glyph-and-value pill, and a primary's title over a detail line.

Every `draw` lays its content out inside the geometry the pair layout gives it (`director.card.header.pair`).
"""

from __future__ import annotations

from collections.abc import Sequence

from director.card.fonts import SEMIBOLD
from director.card.header.glyphs import symbol_prims
from director.card.header.island import Content, Geometry
from director.card.header.pair import CompactTier, PairPrimary, title_floor
from director.card.header.shapes import T
from director.card.header.tokens import (
    BLUE, C_GAP, C_LEAD, C_MINIMAL, C_SYMBOL, C_TRAIL, C_VALUE, ISLAND_FILL, ISLAND_H, LABEL, P_BODY, P_EDGE,
    P_SYMBOL, P_SYMBOL_GAP, P_TITLE, SECONDARY,
)
from director.card.header.type import cap, ellipsize, measure

COMPACT_KEYLINE_ALPHA = 0.40  # the compact's key line, in its accent


def glyph_tier(symbol: str, accent: str, value: str, colour: str = LABEL) -> CompactTier:
    """The glyph and a value (`value` empty: the glyph alone, in a 148 circle)."""
    if not value:
        def minimal(geo: Geometry) -> Content:
            prims = symbol_prims(symbol, geo.x0 + geo.w / 2, geo.cy, C_MINIMAL, accent, ISLAND_FILL, LABEL, BLUE)
            return Content(tuple(prims), accent, COMPACT_KEYLINE_ALPHA)
        return CompactTier(ISLAND_H, False, minimal)

    vx = C_LEAD + C_SYMBOL + C_GAP

    def valued(geo: Geometry) -> Content:
        glyph = symbol_prims(symbol, geo.x0 + C_LEAD + C_SYMBOL / 2, geo.cy, C_SYMBOL, accent, ISLAND_FILL, LABEL,
                             BLUE)
        text = T(geo.x0 + vx, geo.cy + cap(C_VALUE) / 2, C_VALUE, SEMIBOLD, colour, value)
        return Content((*glyph, text), accent, COMPACT_KEYLINE_ALPHA)

    return CompactTier(vx + measure(value, C_VALUE, SEMIBOLD) + C_TRAIL, True, valued)


def glyph_tiers(symbol: str, accent: str, values: Sequence[str], colour: str = LABEL) -> tuple[CompactTier, ...]:
    """A tier per value, richest first, then the glyph alone."""
    return (*(glyph_tier(symbol, accent, v, colour) for v in values if v), glyph_tier(symbol, accent, ""))


def two_lines(title: str, detail: str, accent: str, keyline_alpha: float, symbol: str | None = None,
              cut: bool = True, more: str = "") -> PairPrimary:
    """The pair primary's title over its detail, one type step down from the lone island's, with no leading symbol
    unless `symbol` (an alert's triangle). `more` (" +2") ends the title and is never cut. `cut` False means the title is
    never cut to make room for the compact (its floor is its need); it still ellipsizes when it cannot fit even
    alone."""
    lead = P_SYMBOL + P_SYMBOL_GAP if symbol else 0
    title_w = measure(title + more, P_TITLE, SEMIBOLD)
    detail_w = measure(detail, P_BODY, SEMIBOLD)
    need = 2 * P_EDGE + lead + max(title_w, detail_w)
    least = title_floor(title + more, P_TITLE) if cut else title_w
    floor = min(need, 2 * P_EDGE + lead + max(least, detail_w))

    def draw(geo: Geometry) -> Content:
        room = geo.w - 2 * P_EDGE - lead
        b1, b2 = geo.lines(P_TITLE, P_BODY)
        x = geo.x0 + P_EDGE + lead
        prims = list(symbol_prims(symbol, geo.x0 + P_EDGE + P_SYMBOL / 2, geo.cy, P_SYMBOL, accent, ISLAND_FILL,
                                  LABEL, BLUE)) if symbol else []
        shown = ellipsize(title, P_TITLE, SEMIBOLD, room - measure(more, P_TITLE, SEMIBOLD)) + more
        prims.append(T(x, b1, P_TITLE, SEMIBOLD, LABEL, shown))
        if detail:
            prims.append(T(x, b2, P_BODY, SEMIBOLD, SECONDARY, ellipsize(detail, P_BODY, SEMIBOLD, room)))
        return Content(tuple(prims), accent, keyline_alpha)

    return PairPrimary(need, floor, draw)

"""Two activities at once: the primary island, shortened, and a compact pill to its right.

The pair shares the lone island's row: from the clock (or the margin) to the right margin. The compact ends at the
margin and hugs its content; the primary ends PAIR_GAP before it. Width goes, in this order:

1. The primary's essentials, unellipsized (`PairPrimary.need`).
2. The compact's richest tier that fits the rest of the row.
3. If only the glyph-only tier would fit, the primary's title may give way down to its floor
   (`PairPrimary.floor`) to keep the compact's leanest value tier. An alert's floor is its whole width: its title
   is never cut to make room for the compact, which goes glyph-only instead. (It still ellipsizes when it cannot
   fit even alone.)
4. Otherwise the leanest tier. If even that does not fit, the primary is squeezed: the second activity never
   drops out silently.
5. With the clock on, the primary fills what is left, docked to the clock; its extras (a rain chart, a score's
   period) use the surplus. With the clock off (`capped`) it never grows past its natural width: its essentials
   plus the richest extra that fits (`PairPrimary.extras`). The rest of the row stays empty on the left, and the
   pair stays PAIR_GAP apart against the right margin.

Templates describe their forms here (`PairPrimary`, `CompactTier`), each with a `draw` that lays its content out in
the real geometry, so the layout and the content are decided once, in one place.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from director.card.fonts import SEMIBOLD
from director.card.header.island import Content, Geometry
from director.card.header.tokens import PAIR_GAP, TRUNCATE_FLOOR
from director.card.header.type import measure

Draw = Callable[[Geometry], Content]


@dataclass(frozen=True)
class PairPrimary:
    """The primary's pair form: the width its essentials need, the least it may take, and how to draw it.
    `extras`: its optional forms, richest first, as (the least width that shows it, its natural width)."""

    need: float
    floor: float
    draw: Draw
    extras: tuple[tuple[float, float], ...] = ()

    def natural(self, room: float) -> float:
        """Its width from a room `room` px wide when it may not grow past its content: the richest extra that
        shows, else its essentials, and never more than the room."""
        return min(room, next((w for least, w in self.extras if room >= least), self.need))


@dataclass(frozen=True)
class CompactTier:
    """One form of the compact: its width, whether it carries a value (False: the glyph alone), and its drawing."""

    w: float
    has_value: bool
    draw: Draw


def title_floor(title: str, px: float) -> float:
    """The least width a pair title may be cut to: a fifth off, and never less than its first word and "…"."""
    whole = measure(title, px, SEMIBOLD)
    first = title.split()[0] if title.split() else title
    return max(TRUNCATE_FLOOR * whole, measure(first + "…", px, SEMIBOLD))


def pick_tier(row: float, primary: PairPrimary, tiers: Sequence[CompactTier]) -> CompactTier:
    """The compact's tier for a row `row` px wide (steps 1-4 above)."""
    def fits(tier: CompactTier, need: float) -> bool:
        return need + PAIR_GAP + tier.w <= row

    pick = next((t for t in tiers if fits(t, primary.need)), None)
    if pick is not None and pick.has_value:
        return pick
    valued = [t for t in tiers if t.has_value]
    if valued and fits(valued[-1], min(primary.floor, primary.need)):
        return valued[-1]
    return pick or tiers[-1]


def primary_geometry(x0: float, compact_x0: float, primary: PairPrimary, capped: bool) -> Geometry:
    """The primary's place, ending PAIR_GAP before the compact: from x0, or (`capped`) at its natural width."""
    x1 = compact_x0 - PAIR_GAP
    return Geometry(x1 - primary.natural(x1 - x0) if capped else x0, x1)


def lay_out(x0: float, x1: float, primary: PairPrimary, tiers: Sequence[CompactTier],
            capped: bool = False) -> tuple[Geometry, Content, Geometry, Content]:
    """The primary's and the compact's geometry and content in the row x0..x1 (step 5: `capped` with the clock
    off)."""
    tier = pick_tier(x1 - x0, primary, tiers)
    cgeo = Geometry(x1 - tier.w, x1)
    pgeo = primary_geometry(x0, cgeo.x0, primary, capped)
    return pgeo, primary.draw(pgeo), cgeo, tier.draw(cgeo)

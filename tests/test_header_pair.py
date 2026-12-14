"""The pair layout: how the row beside the clock is shared between the primary island and the compact pill."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from director.card.fonts import SEMIBOLD
from director.card.header.island import Content, Geometry
from director.card.header.pair import CompactTier, PairPrimary, lay_out, title_floor
from director.card.header.tokens import FRAME, MARGIN, PAIR_GAP, TITLE
from director.card.header.type import measure

X1 = FRAME - MARGIN


@dataclass
class Drawn:
    """Records the geometry each form was drawn in."""

    at: list[Geometry] = field(default_factory=list)

    def __call__(self, name: str):
        def draw(geo: Geometry) -> Content:
            self.at.append(geo)
            return Content((), name)
        return draw


def primary(need: float, floor: float | None = None, drawn: Drawn | None = None) -> PairPrimary:
    return PairPrimary(need, need if floor is None else floor, (drawn or Drawn())("primary"))


def tiers(*widths: float, minimal: float | None = 148) -> tuple[CompactTier, ...]:
    valued = tuple(CompactTier(w, True, Drawn()(f"tier{w}")) for w in widths)
    return valued + (() if minimal is None else (CompactTier(minimal, False, Drawn()("minimal")),))


def picked(layout) -> str:
    return layout[3].keyline


def row(x0: float, need: float, *compact: float) -> float:
    """The x0 that leaves a row of exactly need + gap + compact widths."""
    return X1 - (need + PAIR_GAP + sum(compact))


def test_the_compact_takes_its_richest_tier_that_fits_beside_the_primarys_essentials() -> None:
    x0 = row(0, 400, 260)
    assert picked(lay_out(x0, X1, primary(400), tiers(260, 210))) == "tier260"
    assert picked(lay_out(x0 + 1, X1, primary(400), tiers(260, 210))) == "tier210"


def test_the_primary_takes_the_rest_of_the_row_and_the_gap_is_exactly_24() -> None:
    x0 = 300.0
    pgeo, _, cgeo, _ = lay_out(x0, X1, primary(400), tiers(260, 210))
    assert pgeo.x0 == x0 and cgeo.x1 == X1 and cgeo.w == 260
    assert cgeo.x0 - pgeo.x1 == PAIR_GAP


def test_the_compact_ends_at_the_margin_whatever_the_row() -> None:
    for x0 in (64.0, 300.0, 345.0):
        assert lay_out(x0, X1, primary(400), tiers(260, 210))[2].x1 == X1 == 1024


def test_when_only_the_glyph_fits_the_primary_title_gives_way_down_to_its_floor_for_the_leanest_value() -> None:
    x0 = row(0, 430, 210)  # the primary needs 450: only the 148 glyph would fit beside it
    pgeo, _, cgeo, content = lay_out(x0, X1, primary(450, floor=420), tiers(260, 210))
    assert content.keyline == "tier210" and cgeo.w == 210
    assert pgeo.w == 430


def test_below_the_floor_the_compact_goes_glyph_only() -> None:
    x0 = row(0, 410, 210)
    assert picked(lay_out(x0, X1, primary(450, floor=420), tiers(260, 210))) == "minimal"


def test_an_uncuttable_primary_keeps_its_whole_title_and_the_compact_goes_glyph_only() -> None:
    x0 = row(0, 440, 210)  # a title that could be cut by 10 px would keep the value
    pgeo, _, cgeo, content = lay_out(x0, X1, primary(450, floor=450), tiers(260, 210))
    assert content.keyline == "minimal" and cgeo.w == 148 and pgeo.w >= 450


def test_when_even_the_glyph_does_not_fit_the_compact_still_shows_and_the_primary_is_squeezed() -> None:
    drawn = Drawn()
    x0 = row(0, 300, 148)
    pgeo, _, cgeo, content = lay_out(x0, X1, primary(450, floor=420, drawn=drawn), tiers(260, 210))
    assert content.keyline == "minimal" and cgeo.w == 148
    assert drawn.at == [pgeo] and pgeo.w == 300


def test_a_score_compact_with_no_glyph_tier_keeps_its_leanest_tier() -> None:
    x0 = row(0, 300, 168)
    assert picked(lay_out(x0, X1, primary(450), tiers(279, 168, minimal=None))) == "tier168"


def test_the_forms_are_drawn_in_the_geometry_the_layout_gives_them() -> None:
    drawn = Drawn()
    pgeo, pc, cgeo, cc = lay_out(300.0, X1, primary(400, drawn=drawn), tiers(260))
    assert drawn.at == [pgeo] and pc.keyline == "primary" and cc.keyline == "tier260"


@pytest.mark.parametrize("title", ["Garage door open", "Severe Thunderstorm Warning", "Wind Advisory"])
def test_a_title_may_lose_a_fifth_of_its_width(title) -> None:
    whole = measure(title, 44, SEMIBOLD)
    assert title_floor(title, 44) == pytest.approx(max(0.8 * whole, measure(title.split()[0] + "…", 44, SEMIBOLD)))


def test_a_title_is_never_cut_below_its_first_word() -> None:
    title = "Thunderstorms 2"
    assert title_floor(title, TITLE) == measure("Thunderstorms…", TITLE, SEMIBOLD)


def test_the_title_and_body_lines_follow_the_type_they_are_set_in() -> None:
    geo = Geometry(300.0)
    assert geo.lines() == geo.lines(TITLE, 44)
    assert geo.lines(44, 40) != geo.lines()

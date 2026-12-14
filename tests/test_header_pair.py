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


# ---- the design mock's cases, through the real templates -------------------------------------------------------

from director.activities.logos import NO_LOGOS  # noqa: E402
from director.card.header.clock import clock_slot  # noqa: E402
from director.card.header.templates import TEMPLATES  # noqa: E402
from director.card.header.tokens import C_LEAD, C_TRAIL, ISLAND_GAP, P_EDGE  # noqa: E402
from tests.island_padding import content_insets  # noqa: E402
from tests.pair_cases import CASES  # noqa: E402
from tests.test_header_island import TIMES, TZ  # noqa: E402

# The reference renderer's "primary N px · compact M px (tier k/n)" for each case, at 9:14 and 10:30.
MOCK = {
    ("alert+rain", "9:14"): (521, 148, 3, 3), ("alert+rain", "10:30"): (476, 148, 3, 3),
    ("rain+alert", "9:14"): (403, 266, 1, 2), ("rain+alert", "10:30"): (358, 266, 1, 2),
    ("score+text", "9:14"): (417, 252, 1, 2), ("score+text", "10:30"): (372, 252, 1, 2),
    ("text+score", "9:14"): (485, 184, 2, 2), ("text+score", "10:30"): (440, 184, 2, 2),
}


def mock_case(case: str, at: str):
    now = TIMES[at]
    (first, second), data = CASES[case](now)
    primary = TEMPLATES[first.template.type].pair(first, data[first.entity], now, TZ, NO_LOGOS)
    tiers = TEMPLATES[second.template.type].compact(second, data[second.entity], now, TZ, NO_LOGOS)
    x0 = MARGIN + clock_slot(now, TZ).width + ISLAND_GAP
    return lay_out(x0, X1, primary, tiers), tiers


@pytest.mark.parametrize("case,at", MOCK)
def test_the_real_templates_reproduce_the_mocks_widths_and_tiers(case, at) -> None:
    (pgeo, _, cgeo, content), tiers = mock_case(case, at)
    index = next(i for i, t in enumerate(tiers) if t.draw(cgeo) == content)
    assert (round(pgeo.w), round(cgeo.w), index + 1, len(tiers)) == MOCK[(case, at)]


@pytest.mark.parametrize("case,at", MOCK)
def test_both_islands_keep_their_pair_padding(case, at) -> None:
    (pgeo, pc, cgeo, cc), _ = mock_case(case, at)
    assert content_insets(pgeo, pc).within(P_EDGE, P_EDGE), content_insets(pgeo, pc)
    assert content_insets(cgeo, cc).within(C_LEAD, C_TRAIL if case != "text+score" else C_LEAD), \
        content_insets(cgeo, cc)


# ---- the width cap: with the clock off the primary never grows past its natural width ------------------------------

def test_capped_the_primary_takes_its_natural_width_against_the_compact_and_leaves_the_rest_empty() -> None:
    pgeo, _, cgeo, _ = lay_out(MARGIN, X1, primary(400), tiers(260, 210), capped=True)
    assert pgeo.w == 400 and pgeo.x0 > MARGIN
    assert cgeo.x1 == X1 and cgeo.x0 - pgeo.x1 == PAIR_GAP


def test_capped_an_optional_part_that_fits_joins_the_natural_width() -> None:
    form = PairPrimary(400, 400, Drawn()("primary"), extras=((500, 640),))
    pgeo, *_ = lay_out(MARGIN, X1, form, tiers(260), capped=True)
    assert pgeo.w == 640


def test_capped_the_primary_still_takes_the_whole_row_when_that_is_less_than_natural() -> None:
    x0 = row(0, 400, 260)
    form = PairPrimary(400, 400, Drawn()("primary"), extras=((500, 640),))
    pgeo, *_ = lay_out(x0, X1, form, tiers(260), capped=True)
    assert pgeo.x0 == x0 and pgeo.w == 400


from director.card.header.templates.rain import CHART_LONG, PAIR_CHART_GAP  # noqa: E402
from director.card.header.templates.rain_chart import MIN_CHART  # noqa: E402
from tests.test_header_island import Ha, header  # noqa: E402


def clock_off_pose(case: str, at: str):
    now = TIMES[at]
    activities, data = CASES[case](now)
    ha = Ha(**{entity.replace(".", "__"): value for entity, value in data.items()})
    return header(*activities, ha=ha, clock=False).pose(now, None)


def lone_form(case: str, at: str) -> PairPrimary:
    now = TIMES[at]
    (first, _), data = CASES[case](now)
    return TEMPLATES[first.template.type].pair(first, data[first.entity], now, TZ, NO_LOGOS)


# rain+alert's natural width (two lines + a 420 px chart) is wider than its clock-off row, so it fills the row.
@pytest.mark.parametrize("case,at", [k for k in MOCK if k[0] != "rain+alert"])
def test_with_the_clock_off_the_pair_sits_against_the_right_edge_and_the_left_stays_empty(case, at) -> None:
    pose = clock_off_pose(case, at)
    p, c = pose.island.geometry, pose.compact.geometry
    assert c.x1 == X1 and c.x0 - p.x1 == pytest.approx(PAIR_GAP)
    assert p.x0 > MARGIN, f"{case} at {at} filled the row: {p.w:.0f} px"


@pytest.mark.parametrize("case", ["alert+rain", "text+score"])
def test_with_the_clock_off_a_text_primary_is_exactly_as_wide_as_its_two_lines(case) -> None:
    assert clock_off_pose(case, "9:14").island.geometry.w == pytest.approx(lone_form(case, "9:14").need)


def test_capped_the_rain_chart_grows_no_wider_than_its_natural_width() -> None:
    form = lone_form("rain+alert", "9:14")
    pgeo, *_ = lay_out(MARGIN, X1, form, tiers(minimal=148)[-1:], capped=True)
    assert pgeo.w == pytest.approx(form.need + PAIR_CHART_GAP + CHART_LONG) and pgeo.x0 > MARGIN


def test_capped_a_rain_row_too_narrow_for_its_least_chart_takes_only_the_two_lines() -> None:
    form = lone_form("rain+alert", "9:14")
    x0 = X1 - 148 - PAIR_GAP - (form.need + PAIR_CHART_GAP + MIN_CHART - 1)
    pgeo, *_ = lay_out(x0, X1, form, tiers(minimal=148)[-1:], capped=True)
    assert pgeo.w == pytest.approx(form.need)


def test_with_the_clock_off_a_rain_primary_wider_than_its_row_fills_it() -> None:
    p = clock_off_pose("rain+alert", "9:14").island.geometry
    assert p.x0 == MARGIN


def test_with_the_clock_off_the_score_keeps_its_period_and_takes_no_more() -> None:
    pose = clock_off_pose("score+text", "9:14")
    texts = [getattr(prim, "s", "") for prim in pose.island.content.prims]
    assert any("P2" in t for t in texts)
    narrower = Geometry(pose.island.geometry.x0 + 1, pose.island.geometry.x1)
    assert not any("P2" in getattr(prim, "s", "") for prim in lone_form("score+text", "9:14").draw(narrower).prims)

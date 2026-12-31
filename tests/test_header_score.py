"""The score template: a mirrored scorebug (crest, score, status, score, crest) with each end washed in its team's
colour, abbreviations only when the clock is off, and the padding rule at every hour."""

from __future__ import annotations

from types import MappingProxyType

import pytest
from PIL import Image

from director.activities.board import ActivityBoard
from director.activities.model import Activity
from director.activities.probe import Invalid, Valid, probe
from director.card.header.paint import paint_header
from director.card.header.shapes import D, Logo, P, T
from director.card.header.source import ActivityHeader
from director.card.header.templates.score import CREST_W, HERO_STEPS, PAIR_HERO
from director.card.header.templates import RENDERERS
from director.card.header.tokens import EDGE, FOOTNOTE, FRAME, ISLAND_H, ISLAND_TOP, RESERVE
from director.card.layout import GOLD
from director.ha import EntityData
from tests.island_padding import insets
from tests.test_header_island import TIMES, TZ, Ha, header

TEAL, RED = "#1f8a8a", "#c8293c"


def score_activity(note: str | None = None) -> Activity:
    template = {"type": "score", **({"note_attribute": note} if note else {})}
    return Activity(id="game", name="Game", enabled=True, entity="sensor.game", template=template)


def game(state: str = "IN", team_score=3, opponent_score=2, **over) -> EntityData:
    attrs = {"team_abbr": "HAR", "opponent_abbr": "SUM", "team_score": team_score, "opponent_score": opponent_score,
             "quarter": "P2", "clock": "12:41", "team_colors": [TEAL, "#ffffff"], "opponent_colors": [RED, "#000000"],
             "team_logo": "https://a.espncdn.com/i/teamlogos/nhl/500/har.png",
             "opponent_logo": "https://a.espncdn.com/i/teamlogos/nhl/500/sum.png", **over}
    return EntityData(state, MappingProxyType(attrs), None)


def pose(at: str = "9:14", clock: bool = True, note: str | None = None, **entity):
    ha = Ha(sensor__game=game(**entity))
    return header(score_activity(note), ha=ha, clock=clock).pose(TIMES[at], None)


def texts(p) -> list[T]:
    return [x for x in p.island.content.prims if isinstance(x, T)]


@pytest.mark.parametrize("note", [None, "last_play"])
@pytest.mark.parametrize("clock", [True, False])
@pytest.mark.parametrize("at", TIMES)
def test_the_scorebug_keeps_the_islands_padding_at_every_hour_with_the_clock_on_and_off(at, clock, note) -> None:
    got = insets(pose(at, clock, note, last_play="Power play").island)
    assert got.ok(), got


def test_a_score_of_one_and_a_score_of_eight_take_the_same_room() -> None:
    def digits(a, b) -> list[tuple[float, float]]:
        return [(t.x, t.base) for t in texts(pose(team_score=a, opponent_score=b)) if t.px == HERO_STEPS[0]]

    assert digits(1, 1) == digits(8, 8) == digits(1, 8) == digits(8, 1)


def test_scores_are_big_bold_and_tabular_so_a_digit_change_moves_nothing_else() -> None:
    one = pose(team_score=1, opponent_score=1)
    eight = pose(team_score=8, opponent_score=8)
    assert [t.weight for t in texts(one) if t.px == HERO_STEPS[0]] == [700, 700]
    rest = lambda p: [(t.s, t.x) for t in texts(p) if t.px != HERO_STEPS[0]]  # noqa: E731
    assert rest(one) == rest(eight)


@pytest.mark.parametrize("at", TIMES)
def test_abbreviations_appear_only_with_the_clock_off(at) -> None:
    on = {t.s for t in texts(pose(at, clock=True))}
    off = {t.s for t in texts(pose(at, clock=False))}
    assert not {"HAR", "SUM"} & on and {"HAR", "SUM"} <= off


COLON_LIFT = 8  # a lifted colon sits this close to its digits' baseline; separate rows are further apart


def rows(p, px: int = FOOTNOTE) -> list[tuple[str, str]]:
    """The island's text at `px`, top row first: (the characters left to right, the first one's colour)."""
    runs: list[list[T]] = []
    for t in sorted((t for t in texts(p) if t.px == px), key=lambda t: t.base):
        if runs and t.base - runs[-1][-1].base < COLON_LIFT:
            runs[-1].append(t)
        else:
            runs.append([t])
    return [("".join(t.s for t in sorted(r, key=lambda t: t.x)), min(r, key=lambda t: t.x).color) for r in runs]


def test_the_status_stacks_the_period_over_the_game_clock_with_the_clock_on_and_sits_on_one_line_with_it_off() -> None:
    assert [text for text, _ in rows(pose(clock=True))] == ["P2", "12:41"]  # stacked, the period above
    off = rows(pose(clock=False, note="last_play", last_play="Power play"))
    assert [text for text, _ in off] == ["P212:41", "HARSUM", "Power play"]  # the status on one line, the abbreviations beside the scores, the note below
    assert off[-1][1] == GOLD


def test_the_note_is_for_the_clock_off_layout_only_and_only_when_the_attribute_has_a_value() -> None:
    def shown(**kw) -> bool:
        return any(text == "Power play" for text, _ in rows(pose(**kw)))

    assert shown(clock=False, note="last_play", last_play="Power play")
    assert not shown(clock=True, note="last_play", last_play="Power play")
    assert not shown(clock=False, note="last_play")  # the attribute has no value
    assert not shown(clock=False, last_play="Power play")  # the activity names no note attribute


def test_a_live_game_has_the_red_dot_and_nothing_but_in_is_active_by_default() -> None:
    assert any(isinstance(p, D) and p.color == "#ff4245" for p in pose().island.content.prims)
    for state in ("PRE", "POST", "unknown"):
        ha = Ha(sensor__game=game(state))
        assert header(score_activity(), ha=ha).pose(TIMES["9:14"], None).island is None
    assert probe(score_activity(), game("POST"), TIMES["9:14"]) == Valid(False)
    assert probe(score_activity(), game("IN"), TIMES["9:14"]) == Valid(True)
    assert isinstance(probe(score_activity(), EntityData("IN", MappingProxyType({}), None), TIMES["9:14"]), Invalid)


def _tint(p, x_from_end: float, left: bool) -> tuple[int, int, int]:
    base = Image.new("RGB", (FRAME, FRAME), (0, 0, 0))
    geo = p.island.geometry
    out = paint_header(base, p)
    x = round(geo.x0 + x_from_end) if left else round(geo.x1 - x_from_end)
    return out.getpixel((x, round(geo.top + 10)))  # above the content, inside the cap


def test_each_end_of_the_island_is_washed_in_its_teams_colour_and_the_middle_stays_black() -> None:
    p = pose(clock=False)
    left, right = _tint(p, 90, True), _tint(p, 90, False)
    assert left[1] > left[0] and left[2] > left[0]  # teal: green and blue over red
    assert right[0] > right[1] and right[0] > right[2]  # red
    mid = paint_header(Image.new("RGB", (FRAME, FRAME)), p).getpixel((round(p.island.geometry.x0 + p.island.geometry.w / 2),
                                                                      ISLAND_TOP + 12))
    assert mid == (0, 0, 0)


def test_a_team_without_usable_colours_gets_a_neutral_wash_and_crest_not_a_failure() -> None:
    p = pose(team_colors=None, opponent_colors=["not a colour"])
    assert p.island is not None and insets(p.island).ok()


@pytest.mark.parametrize("at", TIMES)
def test_three_digit_scores_do_not_run_into_the_status_block(at) -> None:
    p = pose(at, clock=True, team_score=112, opponent_score=108)
    mid = p.island.geometry.x0 + p.island.geometry.w / 2
    glyph = lambda t: (t.x - t.px * 0.3, t.x + t.px * 0.3)  # noqa: E731  (a digit's ink, generously)
    scores = [t for t in texts(p) if t.px >= 54 and t.s.isdigit()]
    status = [t for t in texts(p) if t.px == FOOTNOTE]
    s_lo, s_hi = min(glyph(t)[0] for t in status), max(glyph(t)[1] for t in status)
    left = max(glyph(t)[1] for t in scores if t.x < mid)
    right = min(glyph(t)[0] for t in scores if t.x > mid)
    assert left < s_lo and s_hi < right, at
    assert insets(p.island).ok()


def test_a_score_that_is_not_a_number_reads_as_a_dash_rather_than_failing_the_draw() -> None:
    p = pose(team_score="x", opponent_score="n/a")
    assert p.island is not None and "–" in {t.s for t in texts(p)}


def test_the_score_renderer_is_registered() -> None:
    assert "score" in RENDERERS


def test_the_wash_fades_with_its_content_in_a_transition() -> None:
    from dataclasses import replace

    from director.card.header.paint import HeaderPose

    p = pose(clock=False)
    half = HeaderPose(p.clock, replace(p.island, alpha=0.5))
    full, faded = _tint(p, 90, True), _tint(half, 90, True)
    assert 0 < faded[1] < full[1]


# ---- logos ---------------------------------------------------------------------------------------------

class FakeLogos:
    """A logo source whose contents a test controls; `version` moves when one is added."""

    def __init__(self) -> None:
        self.have: dict[str, Image.Image] = {}
        self.version = 0

    def get(self, url: str):
        return self.have.get(url)

    def add(self, url: str, colour: tuple[int, int, int, int]) -> None:
        self.have[url] = Image.new("RGBA", (96, 96), colour)
        self.version += 1


def logo_pose(logos, at: str = "9:14", clock: bool = True):
    ha = Ha(sensor__game=game())
    h = ActivityHeader(TZ, ActivityBoard(lambda: (score_activity(),), ha), clock, logos)
    return h, h.pose(TIMES[at], None)


def _mark_pixel(p, left: bool) -> tuple[int, int, int]:
    base = Image.new("RGB", (FRAME, FRAME))
    geo = p.island.geometry
    cx = geo.x0 + EDGE + CREST_W / 2 if left else geo.x1 - EDGE - CREST_W / 2
    return paint_header(base, p).getpixel((round(cx), round(geo.cy)))


def test_without_the_logo_the_crest_is_drawn_in_the_team_colour_and_with_it_the_logo_replaces_it() -> None:
    logos = FakeLogos()
    _, p = logo_pose(logos)
    assert not any(isinstance(x, Logo) for x in p.island.content.prims)
    assert any(isinstance(x, P) and x.color == TEAL for x in p.island.content.prims)  # the shield
    logos.add("https://a.espncdn.com/i/teamlogos/nhl/500/har.png", (250, 0, 250, 255))
    _, p = logo_pose(logos)
    assert sum(isinstance(x, Logo) for x in p.island.content.prims) == 1
    assert not any(isinstance(x, P) and x.color == TEAL for x in p.island.content.prims)
    r, g, b = _mark_pixel(p, left=True)
    assert r > 200 and b > 200 and g < 60  # the logo's own colour, not the wash's
    assert insets(p.island).ok()


@pytest.mark.parametrize("at", TIMES)
@pytest.mark.parametrize("clock", [True, False])
def test_a_logo_that_fills_its_box_still_keeps_the_end_padding(at, clock) -> None:
    logos = FakeLogos()
    for suffix in ("har", "sum"):
        logos.add(f"https://a.espncdn.com/i/teamlogos/nhl/500/{suffix}.png", (255, 255, 255, 255))
    _, p = logo_pose(logos, at, clock)
    assert insets(p.island).ok(), insets(p.island)


def test_a_logo_arriving_changes_the_header_key_so_the_feed_repaints_without_any_state_change() -> None:
    logos = FakeLogos()
    h, _ = logo_pose(logos)
    before = h.key(TIMES["9:14"])
    assert h.key(TIMES["9:14"]) == before
    logos.add("https://a.espncdn.com/i/teamlogos/nhl/500/har.png", (1, 2, 3, 255))
    after = h.key(TIMES["9:14"])
    assert after != before and h.shown(after) == h.shown(before) == "game"  # a repaint, not a transition


def test_a_team_whose_colours_are_all_too_dark_for_the_black_island_gets_the_neutral_colour() -> None:
    from director.card.header.templates.score import NEUTRAL, team_colour

    assert team_colour(["#000000", "#050505"]) == NEUTRAL
    assert team_colour(["#000000", TEAL]) == TEAL  # a usable one still wins
    assert team_colour(["#000000", "#ffffff"]) == "#ffffff"


# ---- two at once ------------------------------------------------------------------------------------------------

from datetime import datetime, timezone  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

from director.activities.logos import NO_LOGOS  # noqa: E402
from director.card.fonts import BOLD, SEMIBOLD  # noqa: E402
from director.card.header.island import Geometry  # noqa: E402
from director.card.header.templates import TEMPLATES  # noqa: E402
from director.card.header.templates.score import LIVE_DOT, SCORE_CLEAR  # noqa: E402
from director.card.header.tokens import C_GAP, C_LEAD, C_SCORE_PX, C_SYMBOL, P_EDGE  # noqa: E402
from director.card.header.type import measure, numeric_w  # noqa: E402

AT = datetime(2026, 12, 7, 2, 14, tzinfo=timezone.utc)
NY = ZoneInfo("America/New_York")


def test_a_score_compact_is_crest_score_crest_then_the_score_alone_and_never_a_glyph() -> None:
    tiers = TEMPLATES["score"].compact(score_activity(), game(), AT, NY, NO_LOGOS)
    numerals = numeric_w("3", C_SCORE_PX, BOLD) + measure(" – ", C_SCORE_PX, BOLD) + numeric_w("2", C_SCORE_PX, BOLD)
    assert [t.has_value for t in tiers] == [True, True]
    assert tiers[1].w == 2 * C_LEAD + numerals
    assert tiers[0].w == 2 * (C_LEAD + 0.84 * C_SYMBOL + C_GAP) + numerals
    rich, lean = (t.draw(Geometry(700.0, 700.0 + t.w)) for t in tiers)
    assert any(isinstance(p, P) for p in rich.prims) and not any(isinstance(p, P) for p in lean.prims)
    assert [w.color for w in lean.washes] == [TEAL, RED] and [w.end for w in lean.washes] == ["left", "right"]
    assert [p.s for p in lean.prims if isinstance(p, T)] == ["3", " – ", "2"]


def test_a_score_primary_needs_its_crests_scores_and_live_dot_and_shows_the_period_only_with_room() -> None:
    form = TEMPLATES["score"].pair(score_activity(), game(), AT, NY, NO_LOGOS)
    side = CREST_W + 16 + numeric_w("3", PAIR_HERO, BOLD)
    assert form.floor == form.need == 2 * (P_EDGE + side + SCORE_CLEAR) + LIVE_DOT

    def strings(w: float) -> list[str]:
        return [p.s for p in form.draw(Geometry(300.0, 300.0 + w)).prims if isinstance(p, T)]

    period = 10 + measure("P2", FOOTNOTE, SEMIBOLD)  # the dot's gap and the period beside it
    assert "P2" not in strings(form.need) and "P2" in strings(form.need + period)
    assert "12:41" not in strings(form.need + 400)  # the game clock never shows in a pair


# ---- the default gate and the FINAL label ---------------------------------------------------------------------------

def shown(state: str, **attrs) -> bool:
    ha = Ha(sensor__game=game(state, **attrs))
    return header(score_activity(), ha=ha).pose(TIMES["9:14"], None).island is not None


def test_a_final_shows_only_while_the_source_says_to_show_it() -> None:
    assert shown("POST", show_final=True)
    assert probe(score_activity(), game("POST", show_final=True), TIMES["9:14"]) == Valid(True)
    for attrs in ({}, {"show_final": False}, {"show_final": "true"}, {"show_final": 1}, {"show_final": "yes"}):
        assert not shown("POST", **attrs), attrs  # a Home Assistant entity never has it; only a real bool counts


def test_show_final_does_not_make_a_game_that_has_not_started_active() -> None:
    assert not shown("PRE", show_final=True)
    assert not shown("unknown", show_final=True)


def test_a_team_with_no_game_today_is_inactive_and_has_nothing_to_draw() -> None:
    bare = EntityData("NOT_FOUND", MappingProxyType({"league": "nba", "team_id": "18", "show_final": False}), None)
    assert probe(score_activity(), bare, TIMES["9:14"]) == Valid(False, drawable=False)
    ha = Ha(sensor__game=bare)
    assert header(score_activity(), ha=ha).pose(TIMES["9:14"], None).island is None


def test_active_when_still_overrides_the_default_gate() -> None:
    activity = Activity(id="game", name="Game", enabled=True, entity="sensor.game", template={"type": "score"},
                        active_when={"type": "ha_state", "entity_id": "sensor.game", "match": {"equals": "PRE"},
                                     "hold_after_min": 5, "max_min": None})
    ha = Ha(sensor__game=game("PRE"))
    assert header(activity, ha=ha).pose(TIMES["9:14"], None).island is not None


def test_a_final_reads_final_with_no_live_dot_and_no_clock_line_for_any_entity() -> None:
    activity = Activity(id="game", name="Game", enabled=True, entity="sensor.game", template={"type": "score"},
                        active_when={"type": "ha_state", "entity_id": "sensor.game", "match": {"equals": "POST"},
                                     "hold_after_min": 5, "max_min": None})
    ha = Ha(sensor__game=game("POST", quarter=4, clock="Final"))  # a Home Assistant entity: no show_final
    p = header(activity, ha=ha).pose(TIMES["9:14"], None)
    assert [text for text, _ in rows(p)] == ["FINAL"]
    assert not any(isinstance(x, D) for x in p.island.content.prims)


@pytest.mark.parametrize("attrs, want", [
    (dict(league="nba", quarter=2, clock="5:00 - 2nd"), ["Q2", "5:00"]),  # the suffix is gone, not cut to `5:00 - 2`
    (dict(league="nhl", quarter=2, clock="12:41 - 2nd"), ["P2", "12:41"]),
    (dict(league="nba", quarter=2, clock="Halftime"), ["HALF"]),
    (dict(league="mlb", quarter=5, clock="Top 5th"), ["▲5"]),  # baseball has no clock line
])
def test_a_live_game_reads_its_sports_period_over_the_bare_game_clock(attrs, want) -> None:
    ha = Ha(sensor__game=game(**attrs))  # `clock` is the entity's attribute here, not the header's clock switch
    p = header(score_activity(), ha=ha, clock=True).pose(TIMES["9:14"], None)
    assert [text for text, _ in rows(p)] == want


# ---- away on the left, home on the right -------------------------------------------------------------------------

def _sides(prims) -> tuple[list[str], list[str]]:
    """(abbreviations, scores) left to right, from a form's text prims."""
    found = sorted((p for p in prims if isinstance(p, T)), key=lambda t: t.x)
    return [t.s for t in found if t.s in ("HAR", "SUM")], [t.s for t in found if t.s in ("3", "2") and t.px != FOOTNOTE]


def _form(form: str, **attrs):
    """One form's content, drawn from a followed team (HAR, teal, 3) and its opponent (SUM, red, 2)."""
    if form == "full":
        return pose(clock=False, **attrs).island.content
    entity = game(**attrs)
    if form == "pair":
        primary = TEMPLATES["score"].pair(score_activity(), entity, AT, NY, NO_LOGOS)
        return primary.draw(Geometry(300.0, 300.0 + primary.need))
    tier = TEMPLATES["score"].compact(score_activity(), entity, AT, NY, NO_LOGOS)[0]
    return tier.draw(Geometry(700.0, 700.0 + tier.w))


@pytest.mark.parametrize("form", ["full", "pair", "compact"])
@pytest.mark.parametrize("homeaway, followed_is_left", [
    ("home", False), ("away", True), (None, True), ("neutral", True),
])
def test_the_away_team_is_on_the_left_and_the_home_team_on_the_right(form, homeaway, followed_is_left) -> None:
    other = {"home": "away", "away": "home"}.get(homeaway)
    attrs = {} if homeaway is None else {"team_homeaway": homeaway, "opponent_homeaway": other}
    content = _form(form, **attrs)

    ordered = lambda followed, opponent: [followed, opponent] if followed_is_left else [opponent, followed]  # noqa: E731
    abbrs, scores = _sides(content.prims)
    assert scores == ordered("3", "2")
    assert abbrs == (ordered("HAR", "SUM") if form == "full" else [])  # only the full scorebug has them
    assert [w.color for w in content.washes] == ordered(TEAL, RED)
    assert [w.end for w in content.washes] == ["left", "right"]
    crests = sorted((p for p in content.prims if isinstance(p, P) and p.color in (TEAL, RED)), key=lambda p: p.pts[0][0])
    assert list(dict.fromkeys(p.color for p in crests)) == ordered(TEAL, RED)

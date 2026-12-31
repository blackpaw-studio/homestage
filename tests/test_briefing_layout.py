"""Where the briefing card puts things. Invariants over every density, measured with the card's real type."""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from itertools import combinations, product

import pytest

from director.card.agenda_layout import BOTTOM, CAP, MARGIN, RIGHT, SMALL, TOP
from director.card.briefing_chart import Plot
from director.card.briefing_layout import FEW_EVENTS, Art, cut, joined_line, layout_briefing
from director.card.briefing_render import BriefingRenderer
from director.card.briefing_state import BriefingContent, Chart, Now, Outlook, Reading, Row
from director.card.header.shapes import D
from director.card.header.tokens import BLUE, ORANGE
from director.card.layout import ELLIPSIS, GOLD, TEXT, TEXT2, Text
from director.card.render import measure

ROUNDING = 2  # px: the hero's side bearing and advance widths against the exact margin
OVERHANG = Plot(0, 1, 0, 1, 6).halo / 2  # px: how far the chart's dot, or an icon's rays, may hang past the margin
LONG = "Quarterly planning review with the whole extended design team and partners"

HOURS = tuple((float(h), 40.0 + min(h, 28 - h)) for h in range(24))
WET = tuple((float(h), 80) for h in range(15, 21))
CHART = Chart(HOURS, WET, 7.2, (6.25, "6:15 AM"), (17.95, "5:57 PM"))
DAYS = (Outlook("Wed", "rain", 52, 43), Outlook("Thu", "partly", 55, 39), Outlook("Fri", "sun", 61, 42))
WEATHER = BriefingContent(
    "Wednesday, September 30", Now(48, "Cloudy", "cloud", 57, 41, 80),
    summary=("Rain from 3 PM, bring an umbrella", "Rain from 3 PM"), days=DAYS, chart=CHART,
    home=("Trash tonight", "2 packages"), games=(Row("Harbor at Summit", "7:05 PM"),),
    tomorrow=Row("Vet appointment", "Tomorrow 10:30 AM"))
BAD_AIR = {"air": Reading("212", "Very unhealthy"), "uv": Reading("11", "Extreme")}
NO_FORECAST = {"now": None, "days": (), "chart": None, "summary": (), "uv": None}
VARIANTS = {
    "plain": {}, "bad air": BAD_AIR, "air only": {"air": Reading("212", "Very unhealthy")},
    "uv only": {"uv": Reading("9", "Very high")},
    "no forecast": NO_FORECAST, "bad air alone": {**BAD_AIR, **NO_FORECAST},
    "no calendars": {"events": (), "tomorrow": None, "games": ()}, "no extras": {"home": (), "games": ()},
    "nothing at all": {**NO_FORECAST, "events": (), "tomorrow": None, "games": (), "home": ()},
    "no chart": {"chart": None}, "no icons": {"now": replace(WEATHER.now, icon=None, word=None),
                                              "days": tuple(replace(d, icon=None) for d in DAYS)},
    "wordy": {"now": Now(101, "Freezing drizzle", "rain", 101, -12, 100), **BAD_AIR},
    "wide": {"now": Now(-12, "Partly cloudy", "partly", 101, -12, 100),
             "days": tuple(replace(d, high=101, low=-12) for d in DAYS)},
    "frozen": {"days": tuple(replace(d, high=-12, low=-25) for d in DAYS)},
}


def rows(count: int, title: str = "Haircut") -> tuple[Row, ...]:
    return tuple(Row(f"{title} {i}", f"{10 + i % 3}:30 AM") for i in range(count))


def scene(events: int, variant: str = "plain", title: str = "Haircut") -> BriefingContent:
    return replace(WEATHER, **{"events": rows(events, title), **VARIANTS[variant]})


@lru_cache(maxsize=None)
def place(c: BriefingContent):
    return layout_briefing(c, measure)


@lru_cache(maxsize=None)
def box(op) -> tuple[float, float, float, float]:
    """Left, top (of the capitals), right, bottom (the baseline)."""
    if isinstance(op, Art):
        return op.x, op.y, op.x + op.w, op.y + op.h
    w = measure(op.s, op.size, op.weight)
    x = op.x - {"left": 0, "center": w / 2, "right": w}[op.align]
    return x, op.base - op.size * CAP, x + w, op.base


def overlap(a, b) -> bool:
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = box(a), box(b)
    return min(ax1, bx1) - max(ax0, bx0) > 0.01 and min(ay1, by1) - max(ay0, by0) > 0.01


def texts(ops) -> list[str]:
    return [op.s for op in ops if isinstance(op, Text)]


def art(ops) -> list[Art]:
    return [op for op in ops if isinstance(op, Art)]


CASES = tuple(product((0, 1, 3, 4, 8), VARIANTS, ("Haircut", LONG)))


@pytest.fixture(params=CASES, ids=lambda case: f"{case[0]}-{case[1]}-{'long' if case[2] == LONG else 'short'}")
def case(request):
    content = scene(*request.param)
    return content, place(content)


# ---- what holds for every card ------------------------------------------------------------------------------

def test_nothing_overlaps(case):
    clashes = [(a, b) for a, b in combinations(case[1], 2) if overlap(a, b)]
    assert clashes == []


def test_everything_stays_inside_the_margins(case):
    for op in case[1]:
        slack = OVERHANG if isinstance(op, Art) else ROUNDING + (op.size * 0.03 if op.x < MARGIN else 0)
        left, top, right, bottom = box(op)
        assert left >= MARGIN - slack and right <= RIGHT + slack, op
        assert top >= TOP - 0.01 and bottom <= BOTTOM + ROUNDING, op


def test_no_text_is_smaller_than_the_small_size(case):
    assert all(op.size >= SMALL for op in case[1] if isinstance(op, Text))


def test_colours_keep_their_meaning(case):
    content, ops = case
    by_colour = {color: [op.s for op in ops if isinstance(op, Text) and op.color == color] for color in
                 (GOLD, BLUE, ORANGE)}
    readings = [r.value for r in (content.air, content.uv) if r is not None]

    assert by_colour[GOLD] == ["Today"]
    assert all(s.endswith(("% rain", "% snow")) for s in by_colour[BLUE])
    assert [s.split()[0] for s in by_colour[ORANGE]] == readings
    assert {op.color for op in ops if isinstance(op, Text)} <= {GOLD, BLUE, ORANGE, TEXT, TEXT2}


def test_every_event_is_a_row_or_counted(case):
    content, ops = case
    listed = sum(1 for op in ops if isinstance(op, Text) and op.align == "right" and "Tomorrow" not in op.s)
    counted = next((int(s.split()[0]) for s in texts(ops) if "more today" in s), 0)
    assert listed + counted == len(content.events)


def test_every_number_of_the_weather_is_shown(case):
    content, ops = case
    said = " ".join(texts(ops)).split()
    if content.now is not None:
        assert {f"{content.now.temp}°", f"{content.now.high}°", f"{content.now.low}°"} <= set(said)
        assert content.now.rain_pct is None or f"{content.now.rain_pct}%" in said
    assert all(f"{d.high}°" in said and f"{d.low}°" in said and d.name in said for d in content.days)


# ---- the densities ------------------------------------------------------------------------------------------

def test_the_chart_is_wide_on_a_free_day_small_beside_a_few_events_and_gone_on_a_full_one():
    def widest(events):
        return max(op.w for op in art(place(scene(events))))

    assert widest(0) > RIGHT - MARGIN > widest(3) > widest(FEW_EVENTS + 1)


@pytest.mark.parametrize("events, shown", ((0, True), (1, True), (2, True), (3, False), (4, False)))
def test_tomorrow_takes_a_free_row(events, shown):
    assert ("Vet appointment" in texts(place(scene(events)))) is shown


def test_a_full_day_counts_what_it_leaves_out():
    one, several = place(scene(8)), place(replace(scene(8), games=(Row("Lakes vs Ridge", "7:05 PM"),
                                                                   Row("Harbor at Summit", "8:40 PM"))))

    assert "4 more today · Harbor at Summit 7:05 PM" in texts(one)
    assert "4 more today · 2 games from 7:05 PM" in texts(several)


def test_a_game_with_a_long_name_is_counted_on_a_full_day():
    ops = place(replace(scene(8), games=(Row("Northern Lakeshore at Southern Mountainside", "10:05 PM"),)))

    assert "4 more today · 1 game at 10:05 PM" in texts(ops)


@pytest.mark.parametrize("events", (0, 1, 3, 4))
def test_bad_air_and_uv_show_with_any_number_of_events(events):
    ops = place(scene(events, "bad air"))

    assert any("212" in s for s in texts(ops)) and any("11" in s for s in texts(ops))


@pytest.mark.parametrize("events", (0, 1, 3, 4, 8))
def test_rain_is_never_dropped(events):
    for variant in ("plain", "bad air", "wordy", "wide"):
        assert any("% rain" in s for s in texts(place(scene(events, variant)))), variant


@pytest.mark.parametrize("events", (1, 3, 4, 8))
def test_events_move_up_without_a_forecast(events):
    def first_row(variant):
        return next(op.base for op in place(scene(events, variant)) if isinstance(op, Text) and op.s == "Haircut 0")

    assert first_row("no forecast") < first_row("plain")


def test_the_reading_columns_close_up_before_they_lose_a_word():
    hot = tuple(replace(d, high=109, low=85) for d in DAYS)
    ops = place(replace(scene(3), days=hot, air=Reading("125", "Poor"), uv=Reading("10", "Very high")))

    assert {"Poor", "Very high"} <= set(texts(ops))


# ---- the chart's labels -------------------------------------------------------------------------------------

@pytest.mark.parametrize("sunrise, sunset, noon", (((6.25, "6:15 AM"), (17.95, "5:57 PM"), True),
                                                   ((10.5, "10:30 AM"), (14.0, "2:00 PM"), False),
                                                   ((11.5, "11:30 AM"), (12.5, "12:30 PM"), False),
                                                   ((4.0, "4:00 AM"), (24.5, "12:30 AM"), True), (None, None, True)))
def test_noon_gives_way_to_sunrise_and_sunset(sunrise, sunset, noon):
    ops = place(replace(scene(0), chart=replace(CHART, sunrise=sunrise, sunset=sunset)))

    assert ("Noon" in texts(ops)) is noon
    assert all(sun is None or sun[1] in texts(ops) for sun in (sunrise, sunset))
    assert not any(overlap(a, b) for a, b in combinations(ops, 2))


# ---- lines that are too long --------------------------------------------------------------------------------

def test_a_title_is_cut_at_a_word_break():
    short = cut(LONG, 56, 600, measure)

    assert short.endswith(ELLIPSIS) and measure(short, 56, 600) <= 600
    assert LONG.startswith(short[:-1]) and LONG[len(short) - 1] == " "


def test_one_endless_word_is_still_cut_to_fit():
    short = cut("Donaudampfschifffahrtsgesellschaft" * 2, 56, 600, measure)

    assert short.endswith(ELLIPSIS) and measure(short, 56, 600) <= 600


def test_a_shorter_summary_is_taken_before_a_cut_one():
    wordy = replace(scene(3), summary=("Storms from 10:30 AM, bring an umbrella with you", "Storms from 10:30 AM"))

    assert "Storms from 10:30 AM" in texts(place(wordy))


def test_a_joined_line_drops_whole_items_games_first():
    games, home = ["Harbor at Summit 7:05 PM", "Lakes vs Ridge 8:40 PM"], ["Trash tonight", "x" * 90]

    line = joined_line(games, home, measure)

    assert line == "Harbor at Summit 7:05 PM · Trash tonight"


# ---- painting -----------------------------------------------------------------------------------------------

def test_an_unchanged_card_reuses_its_frame_and_a_new_minute_paints_again():
    renderer, content = BriefingRenderer(544), scene(1)
    first = renderer.render(content).image

    assert renderer.render(scene(1)).image is first
    later = renderer.render(replace(content, chart=replace(CHART, now=12.0))).image
    assert later is not first and later.tobytes() != first.tobytes()


def test_the_same_icon_is_the_same_picture_wherever_it_stands():
    days = tuple(replace(d, icon="sun") for d in DAYS)

    icons = {(a.w, a.h, a.prims) for a in art(place(replace(scene(3), days=days, now=None, chart=None)))}

    assert len(icons) == 1


@pytest.mark.parametrize("size", (544, 1088))
def test_the_dot_is_painted_where_the_layout_puts_it(size):
    content = replace(scene(0), chart=replace(CHART, now=14.0, bars=()))
    chart_art = max(art(place(content)), key=lambda a: a.w)
    dot = next(p for p in chart_art.prims if isinstance(p, D) and p.color == TEXT)
    k = size / 1088

    frame = BriefingRenderer(size).render(content).image

    x, y = (chart_art.x + dot.cx) * k, (chart_art.y + dot.cy) * k
    white = tuple(int(TEXT[i:i + 2], 16) for i in (1, 3, 5))
    assert frame.getpixel((round(x), round(y))) == white
    halo = frame.getpixel((round(x), round(y - (dot.d / 2 + 3) * k)))
    assert max(halo) < 40  # the line's gap round the dot, give or take the resampling

"""The rain template: intensity bands, the headline and its width tiers, and the probe's data rules."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest
from PIL import Image

from director.activities.logos import NO_LOGOS
from director.activities.model import Activity
from director.activities.probe import RainWindow, rain_series, Invalid, Valid, probe, rain_window
from director.card.fonts import SEMIBOLD
from director.card.header.island import Geometry
from director.card.header.shapes import D, L, P, R, T, mask, rgb
from director.card.header.templates import RENDERERS, rain_chart
from director.card.header.templates import rain as rain_template
from director.card.header.templates.rain_chart import (
    HEAVY_MM, LIGHT_MM, band_height, band_name,
)
from director.card.header.tokens import BODY, EDGE, SYMBOL, SYMBOL_GAP, TITLE
from director.card.header.type import measure
from director.ha import EntityData
from tests.island_padding import insets
from tests.test_header_island import TIMES, TZ, Ha, header

UTC = timezone.utc
CHART_GAP = rain_template.CHART_GAP
TIERS = rain_template.CHART_LONG, rain_template.CHART_SYMBOL, rain_template.CHART_MIN


def rain_activity(attribute: str = "forecast", entity: str = "sensor.rain") -> Activity:
    return Activity(id="rain", name="Rain", enabled=True, entity=entity,
                    template={"type": "rain", "attribute": attribute})


def series(start: datetime, mm: list[float]) -> list[dict]:
    return [{"datetime": (start + timedelta(minutes=i)).isoformat(), "precipitation": v} for i, v in enumerate(mm)]


def entity(start: datetime, mm: list[float], attribute: str = "forecast") -> EntityData:
    return EntityData("ok", MappingProxyType({attribute: series(start, mm)}), None)


def storm(starts_in: int = 12, hours: int = 60) -> list[float]:
    """Dry until `starts_in`, a band that builds to heavy about 19 minutes later, and tails off."""
    def at(m: int) -> float:
        if m < starts_in or m > starts_in + 44:
            return 0.0
        return max(0.15, 6.8 * math.exp(-((m - starts_in - 19) / 9.0) ** 2) + 0.35)
    return [at(m) for m in range(hours)]


def scene(at: str, mm: list[float], clock: bool = True, minutes_old: int = 0):
    """The header pose with the rain activity selected, `at` being a TIMES key (the forecast starts at that minute)."""
    now = TIMES[at]
    ha = Ha(sensor__rain=entity(now - timedelta(minutes=minutes_old), mm))
    return header(rain_activity(), ha=ha, clock=clock).pose(now, None), now


def texts(pose) -> list[T]:
    return [p for p in pose.island.content.prims if isinstance(p, T)]


# ---- bands ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mm,name", [(0.2, "Light"), (LIGHT_MM - 0.01, "Light"), (LIGHT_MM, "Moderate"),
                                     (HEAVY_MM - 0.01, "Moderate"), (HEAVY_MM, "Heavy"), (20.0, "Heavy")])
def test_the_band_edges_are_one_and_four_millimetres_an_hour(mm, name) -> None:
    assert band_name(mm) == name


def test_the_chart_stacks_the_three_bands_in_even_thirds_with_the_top_of_the_scale_at_eight() -> None:
    assert band_height(0) == 0
    assert band_height(LIGHT_MM) == pytest.approx(1 / 3)
    assert band_height(HEAVY_MM) == pytest.approx(2 / 3)
    assert band_height(8.0) == pytest.approx(1.0)
    assert band_height(50.0) == 1.0  # past the top of the scale it stays on the chart
    assert [band_height(v) for v in (0.2, 0.5, 2.0, 3.0, 5.0, 7.0)] == sorted(
        band_height(v) for v in (0.2, 0.5, 2.0, 3.0, 5.0, 7.0))


# ---- the data rules ------------------------------------------------------------------------------------

def test_rain_data_covering_less_than_an_hour_is_invalid_and_a_full_hour_is_valid() -> None:
    now = TIMES["9:14"]
    short = probe(rain_activity(), entity(now, [2.0] * 59), now)
    full = probe(rain_activity(), entity(now, [2.0] * 60), now)
    assert isinstance(short, Invalid) and "60" in short.reason
    assert full == Valid(True)


def test_the_window_is_the_next_sixty_minutes_from_the_minute_now_is_in_and_knows_how_much_of_it_is_data() -> None:
    now = datetime(2026, 12, 7, 2, 14, 40, tzinfo=UTC)
    first = now.replace(second=0)
    items = tuple((first + timedelta(minutes=m), 1.5) for m in (-14, -6, 0, 8, 16, 24, 32, 40, 46))
    window = rain_window(items, now)
    assert len(window.mm) == 60
    assert window.known == 47  # minutes 0..46 hold data; the rest of the hour is not in the feed
    assert rain_window(tuple((first + timedelta(minutes=m), 1.5) for m in range(0, 61)), now).known == 60


def test_the_header_draws_the_rain_the_probe_found_and_nothing_when_the_forecast_is_dry() -> None:
    wet, _ = scene("9:14", storm())
    dry, _ = scene("9:14", [0.0] * 60)
    assert wet.island is not None and "rain" in RENDERERS
    assert dry.island is None


# ---- the headline --------------------------------------------------------------------------------------

def test_the_title_counts_down_to_the_rain_over_the_peak_intensity_and_its_time() -> None:
    pose, now = scene("9:14", storm(12))
    title, level, tail = (t.s for t in texts(pose) if t.px in (TITLE, BODY))
    assert title == "Rain in 12 min"
    assert level == "Heavy" and tail.startswith(" by ")
    peak = (now + timedelta(minutes=12 + 19)).astimezone(TZ)
    assert tail == f" by {peak.hour % 12 or 12}:{peak.minute:02d}"


def test_the_intensity_word_is_set_in_its_bands_colour_and_the_rest_in_secondary() -> None:
    pose, _ = scene("9:14", storm())
    word, tail = [t for t in texts(pose) if t.px == BODY]
    assert word.color == rain_template.BAND_HUES["Heavy"] and tail.color != word.color


def test_the_title_counts_down_a_minute_later() -> None:
    now = TIMES["9:14"]
    ha = Ha(sensor__rain=entity(now, storm(12)))
    h = header(rain_activity(), ha=ha)
    first = texts(h.pose(now, None))[0].s
    later = texts(h.pose(now + timedelta(minutes=1), None))[0].s
    assert (first, later) == ("Rain in 12 min", "Rain in 11 min")


def test_while_it_is_raining_the_title_reads_rain_stopping_with_the_minutes_left() -> None:
    mm = [1.2] * 20 + [0.0] * 40
    pose, _ = scene("9:14", mm, clock=False)
    assert texts(pose)[0].s == "Rain stopping in 20 min"
    assert rain_template.heads(rain_template.rain_facts(RainWindow(tuple(mm), 60), TIMES["9:14"], TZ)).terse == "Stops in 20 min"


def test_rain_that_does_not_stop_within_the_hour_says_so() -> None:
    facts = rain_template.rain_facts(RainWindow((0.5,) * 60, 60), TIMES["9:14"], TZ)
    assert facts.start == 0 and facts.stop is None
    assert rain_template.heads(facts).long == "Rain for the next hour"


def _x1_for(head: str, sub: str, symbol: bool, chart: float) -> float:
    """The island's right end that leaves a chart of exactly `chart` px beside this headline."""
    text_w = max(measure(head, TITLE, SEMIBOLD), measure(sub, BODY, SEMIBOLD))
    return EDGE + (SYMBOL + SYMBOL_GAP if symbol else 0) + text_w + CHART_GAP + chart + EDGE


def _drawn(x1: float):
    """(title, has symbol) the template picks for an island from x=0 to `x1`."""
    now = TIMES["9:14"]
    act = rain_activity()
    ent = entity(now, storm(12))
    content = RENDERERS["rain"](act, ent, Geometry(0.0, x1), now, TZ, NO_LOGOS)
    title = next(p.s for p in content.prims if isinstance(p, T) and p.px == TITLE)
    symbol = any(isinstance(p, L) for p in content.prims)  # the raindrops
    return title, symbol


def test_the_headline_takes_the_first_tier_that_leaves_the_chart_its_width() -> None:
    sub = "Heavy by 9:45"
    long, short, terse = "Rain starting in 12 min", "Rain in 12 min", "In 12 min"
    need_long, need_symbol, need_plain = TIERS
    assert _drawn(_x1_for(long, sub, True, need_long)) == (long, True)
    assert _drawn(_x1_for(long, sub, True, need_long) - 2) == (short, True)
    assert _drawn(_x1_for(short, sub, True, need_symbol)) == (short, True)
    assert _drawn(_x1_for(short, sub, True, need_symbol) - 2) == (short, False)
    assert _drawn(_x1_for(short, sub, False, need_plain)) == (short, False)
    assert _drawn(_x1_for(short, sub, False, need_plain) - 2) == (terse, False)


def test_the_intensity_line_stays_at_every_tier() -> None:
    now = TIMES["9:14"]
    for x1 in (200, 420, 560, 700, 1000):
        content = RENDERERS["rain"](rain_activity(), entity(now, storm(12)), Geometry(0.0, x1), now, TZ, NO_LOGOS)
        assert any(isinstance(p, T) and p.s == "Heavy" for p in content.prims), x1


# ---- the chart -----------------------------------------------------------------------------------------

CHART = dict(x0=0.0, x1=300.0, top=0.0, base=60.0, label_base=90.0)
HUE_TOLERANCE = 0x20  # per channel: a slice is the gradient at its midpoint, so the ends are near the stops, not on
CHART_BOX = (320, 100)  # a canvas the chart sits in with room to spare


def _ink(prims) -> Image.Image:
    return mask(prims, CHART_BOX).point(lambda v: 255 if v > 64 else 0)


def _chart(mm: list[float], **over):
    return rain_chart.chart(mm, **{**CHART, **over})


def test_a_dry_minute_draws_no_ink_in_the_area() -> None:
    mm = [0.0] * 30 + [3.0] * 20 + [0.0] * 10
    area = _ink(_chart(mm).area)
    for minute in (3, 10, 20, 58):  # well inside the dry stretches, clear of the curve's skirt
        x = round((minute + 0.5) / 60 * CHART["x1"])
        assert area.crop((x - 1, 0, x + 2, CHART_BOX[1])).getbbox() is None, minute
    assert area.getbbox() is not None  # and the wet stretch did draw


def test_a_dry_hour_draws_nothing_but_the_guides_and_the_axis() -> None:
    assert _chart([0.0] * 60).area == ()


def test_a_heavy_minute_reaches_the_top_third_and_a_light_one_stays_in_the_bottom_third() -> None:
    height = CHART["base"] - CHART["top"]
    heavy = _ink(_chart([0.0] * 20 + [8.0] * 20 + [0.0] * 20).area).getbbox()
    light = _ink(_chart([0.0] * 20 + [0.4] * 20 + [0.0] * 20).area).getbbox()
    assert heavy[1] <= CHART["top"] + height / 3
    assert light[1] >= CHART["base"] - height / 3


def _near(hue: str, want: str) -> bool:
    return all(abs(a - b) <= HUE_TOLERANCE for a, b in zip(rgb(hue), rgb(want)))


def test_the_area_runs_from_cyan_at_the_baseline_through_blue_to_indigo_at_the_top() -> None:
    hues = [p.color for p in _chart([0.0] * 10 + [8.0] * 40 + [0.0] * 10).area]  # bottom slice first
    assert _near(hues[0], rain_chart.CYAN) and _near(hues[-1], rain_chart.INDIGO)
    assert any(_near(h, rain_chart.BLUE) for h in hues)


def test_no_slice_of_the_area_is_painted_over_another_but_by_the_slice_above() -> None:
    zs = [p.z for p in _chart([0.0] * 10 + [8.0] * 40 + [0.0] * 10).area]
    assert zs == sorted(set(zs))


def test_the_axis_labels_are_now_30m_60m_and_drop_the_middle_one_when_the_chart_is_narrow() -> None:
    assert rain_chart.axis_labels(404) == ("Now", "30m", "60m")
    assert rain_chart.axis_labels(174) == ("Now", "60m")
    assert rain_chart.axis_labels(rain_chart.min_width() - 1) == ()  # too narrow for even two: the ticks remain


@pytest.mark.parametrize("width", range(rain_chart.MIN_CHART, 520, 7))
def test_axis_labels_never_overlap_and_keep_their_gap(width) -> None:
    labels = _chart([1.0] * 60, x1=float(width)).labels
    spans = []
    for t in labels:
        w = measure(t.s, t.px, t.weight)
        left = {"ls": t.x, "ms": t.x - w / 2, "rs": t.x - w}[t.anchor]
        spans.append((left, left + w))
    gaps = [b[0] - a[1] for a, b in zip(spans, spans[1:])]
    assert all(g >= rain_chart.AXIS_GAP for g in gaps), (width, gaps)
    assert not spans or spans[0][0] >= 0 and spans[-1][1] <= width + 0.01


def test_two_dotted_guides_mark_the_band_edges_over_a_baseline_with_ticks_at_15_30_45() -> None:
    guides = _chart([1.0] * 60).guides
    dots = [p for p in guides if isinstance(p, D)]
    rows = sorted({round(p.cy, 3) for p in dots})
    height = CHART["base"] - CHART["top"]
    assert rows == [round(CHART["base"] - height * f, 3) for f in (2 / 3, 1 / 3)]
    ticks = sorted(p.x + p.w / 2 for p in guides if isinstance(p, R) and p.h > 2)
    assert ticks == pytest.approx([CHART["x1"] * q for q in (0.25, 0.5, 0.75)])


def test_the_drawn_island_carries_the_chart_inside_its_padding_at_every_hour_with_the_clock_on_and_off() -> None:
    for at in TIMES:
        for clock in (True, False):
            for mm in (storm(12), [1.2] * 20 + [0.0] * 40, storm(0)):
                pose, _ = scene(at, mm, clock=clock)
                got = insets(pose.island)
                assert got.ok(), (at, clock, got)
                assert any(isinstance(p, P) for p in pose.island.content.prims)  # the chart is there


# ---- a feed that stops short of the hour ---------------------------------------------------------------

def test_a_stale_feed_that_rains_throughout_never_says_stopping_and_says_how_far_it_sees() -> None:
    pose, _ = scene("9:14", [2.0] * 61, clock=False, minutes_old=14)
    title = texts(pose)[0].s
    assert "stopping" not in title and title == "Rain for the next 47 min"


def test_rain_that_holds_to_the_end_of_a_short_feed_has_no_stop_and_a_dry_short_feed_does_not_claim_the_hour() -> None:
    now = TIMES["9:14"]
    wet = rain_template.rain_facts(RainWindow((2.0,) * 47 + (0.0,) * 13, 47), now, TZ)
    assert wet.stop is None
    assert rain_template.heads(wet).short == "Rain for the next 47 min" and rain_template.heads(wet).terse == "Rain for 47 min"
    dry = rain_template.rain_facts(RainWindow((0.0,) * 60, 47), now, TZ)
    assert rain_template.heads(dry).long == "No rain for the next 47 min"
    assert rain_template.heads(rain_template.rain_facts(RainWindow((0.0,) * 60, 60), now, TZ)).long == rain_template.DRY_TITLE


def test_a_stop_inside_the_known_minutes_is_still_reported_and_one_past_them_never_is() -> None:
    now = TIMES["9:14"]
    inside = rain_template.rain_facts(RainWindow((2.0,) * 30 + (0.0,) * 30, 47), now, TZ)
    assert inside.stop == 30


def test_the_area_stops_at_the_end_of_the_known_minutes_and_the_rest_of_the_hour_is_left_empty() -> None:
    x1 = CHART["x1"]
    edge = x1 * 47 / 60
    ink = _ink(_chart([2.0] * 60, known=47).area).getbbox()
    assert ink is not None and ink[2] <= edge + 1
    assert _chart([2.0] * 60, known=47).guides == _chart([2.0] * 60).guides  # the guides and axis still span the hour


# ---- gaps inside the feed ------------------------------------------------------------------------------

def _series_of(entity: EntityData) -> tuple:
    return rain_series(entity.attributes, "forecast")


def stepped(start: datetime, mm: list[float], step: int) -> EntityData:
    items = [{"datetime": (start + timedelta(minutes=i * step)).isoformat(), "precipitation": v}
             for i, v in enumerate(mm)]
    return EntityData("ok", MappingProxyType({"forecast": items}), None)


def stepped_scene(mm: list[float], step: int, at: str = "9:14", clock: bool = False):
    now = TIMES[at]
    ha = Ha(sensor__rain=stepped(now, mm, step))
    return header(rain_activity(), ha=ha, clock=clock).pose(now, None), now


def test_a_value_holds_until_the_next_point_so_a_gap_is_not_dry_and_only_minutes_past_the_last_point_are_unknown() -> None:
    now = datetime(2026, 12, 7, 2, 14, 40, tzinfo=UTC)
    first = now.replace(second=0)
    items = tuple((first + timedelta(minutes=m), v) for m, v in ((-3, 1.0), (5, 3.0), (10, 0.0), (20, 2.0)))
    window = rain_window(items, now)
    assert window.mm[0:5] == (1.0,) * 5  # held from the point three minutes ago
    assert window.mm[5:10] == (3.0,) * 5
    assert window.mm[10:20] == (0.0,) * 10
    assert window.known == 21 and window.mm[20] == 2.0


def test_steady_rain_reported_every_five_minutes_is_continuous_rain_with_no_stop() -> None:
    pose, _ = stepped_scene([2.0] * 13, 5)  # 0, 5, ..., 60 min
    assert texts(pose)[0].s == "Rain for the next hour"
    window = rain_window(tuple(_series_of(stepped(TIMES["9:14"], [2.0] * 13, 5))), TIMES["9:14"])
    assert window.known == 60 and set(window.mm) == {2.0}


def test_the_chart_of_steady_rain_reported_every_five_minutes_is_one_unbroken_area() -> None:
    mm = [2.0] * 13
    series = _series_of(stepped(TIMES["9:14"], mm, 5))
    window = rain_window(tuple(series), TIMES["9:14"])
    area = _ink(_chart(list(window.mm), known=window.known).area)
    height = CHART["base"] - CHART["top"]
    row = round(CHART["base"] - height * 0.4)  # inside the moderate band, below its level
    assert all(area.getpixel((x, row)) > 0 for x in range(6, int(CHART["x1"]) - 6))


def test_a_dropped_item_in_a_minutely_feed_holds_the_previous_minute() -> None:
    now = TIMES["9:14"]
    items = [(now + timedelta(minutes=m), 2.0) for m in range(61) if m != 20]
    window = rain_window(tuple(items), now)
    assert window.mm[20] == 2.0 and window.known == 60


# ---- the intensity line while it is raining ------------------------------------------------------------

def body_of(pose) -> list[T]:
    return [t for t in texts(pose) if t.px == BODY]


def test_while_raining_at_the_strongest_the_hour_gets_the_line_reads_the_band_and_now() -> None:
    pose, _ = scene("9:14", [2.0] * 20 + [0.0] * 40, clock=False)
    word, tail = body_of(pose)
    assert (word.s, tail.s) == ("Moderate", " now")
    assert word.color == rain_template.BAND_HUES["Moderate"]


def test_while_raining_it_names_a_later_peak_only_when_it_is_a_heavier_band() -> None:
    light_then_heavy = [0.5] * 10 + [6.0] * 10 + [0.0] * 40
    word, tail = body_of(scene("9:14", light_then_heavy, clock=False)[0])
    assert (word.s, tail.s) == ("Heavy", " by 9:24") and word.color == rain_template.BAND_HUES["Heavy"]
    same_band = [2.0] * 10 + [3.5] * 10 + [0.0] * 40
    word, tail = body_of(scene("9:14", same_band, clock=False)[0])
    assert (word.s, tail.s) == ("Moderate", " now")


def test_a_peak_this_minute_reads_now() -> None:
    word, tail = body_of(scene("9:14", [5.0] * 5 + [0.5] * 55, clock=False)[0])
    assert (word.s, tail.s) == ("Heavy", " now")


def test_rain_still_to_come_keeps_the_peak_and_its_time() -> None:
    word, tail = body_of(scene("9:14", [0.0] * 10 + [0.5] * 5 + [5.0] * 5 + [0.0] * 40, clock=False)[0])
    assert (word.s, tail.s) == ("Heavy", " by 9:29")


# ---- a hold has a limit --------------------------------------------------------------------------------

def test_a_gap_longer_than_the_hold_limit_ends_what_is_known_where_the_gap_starts() -> None:
    now = TIMES["9:14"]
    items = tuple((now + timedelta(minutes=m), 2.0) for m in (*range(0, 11), 40, 41, 42))  # nothing from 11 to 39
    window = rain_window(items, now)
    assert window.known == 11
    assert window.mm[10] == 2.0 and set(window.mm[11:]) == {0.0}  # the later points are not mistaken for this stretch


def test_nothing_is_claimed_inside_or_past_a_long_gap() -> None:
    now = TIMES["9:14"]
    items = [(now + timedelta(minutes=m), 2.0) for m in (*range(0, 11), *range(40, 61))]
    window = rain_window(tuple(items), now)
    facts = rain_template.rain_facts(window, now, TZ)
    assert facts.stop is None and rain_template.heads(facts).long == "Rain for the next 11 min"
    ha = Ha(sensor__rain=EntityData("ok", MappingProxyType({"forecast": [
        {"datetime": at.isoformat(), "precipitation": v} for at, v in items]}), None))
    drawn = header(rain_activity(), ha=ha, clock=False).pose(now, None)
    assert texts(drawn)[0].s == "Rain for the next 11 min"


def test_a_dry_stretch_before_a_long_gap_is_not_called_the_whole_hour() -> None:
    now = TIMES["9:14"]
    items = [(now + timedelta(minutes=m), 0.0) for m in (*range(0, 6), *range(40, 61))]
    facts = rain_template.rain_facts(rain_window(tuple(items), now), now, TZ)
    assert rain_template.heads(facts).long == "No rain for the next 6 min"


def test_a_five_minute_step_is_within_the_hold_limit_and_a_feed_with_no_data_now_is_invalid() -> None:
    now = TIMES["9:14"]
    steps = tuple((now + timedelta(minutes=m), 2.0) for m in range(0, 61, 5))
    assert rain_window(steps, now).known == 60
    items = series(now - timedelta(minutes=14), [2.0, 2.0]) + series(now + timedelta(minutes=30), [2.0] * 31)
    verdict = probe(rain_activity(), EntityData("ok", MappingProxyType({"forecast": items}), None), now)
    assert isinstance(verdict, Invalid) and "gap" in verdict.reason


def test_a_long_gap_that_ends_before_the_current_minute_is_history_and_does_not_cut_the_window() -> None:
    now = TIMES["9:14"]
    items = tuple((now + timedelta(minutes=m), 2.0) for m in (-14, -3, 0, 5))  # 11 minutes between -14 and -3
    window = rain_window(items, now)
    assert window.known == 6 and window.mm[:6] == (2.0,) * 6


# ---- two at once ------------------------------------------------------------------------------------------------

from director.card.header.templates import TEMPLATES  # noqa: E402
from director.card.header.tokens import ISLAND_H, P_BODY, P_EDGE, P_TITLE  # noqa: E402


def compact_values(mm: list[float], at: str = "9:14") -> list[str]:
    now = TIMES[at]
    tiers = TEMPLATES["rain"].compact(rain_activity(), entity(now, mm), now, TZ, NO_LOGOS)
    assert not tiers[-1].has_value and tiers[-1].w == ISLAND_H
    return [next((p.s for p in t.draw(Geometry(600.0, 600.0 + t.w)).prims if isinstance(p, T)), "")
            for t in tiers]


def test_a_rain_compact_counts_down_to_the_rain_in_minutes_then_shorter_then_the_cloud() -> None:
    assert compact_values(storm(12)) == ["12 min", "12m", ""]


def test_a_rain_compact_while_raining_says_when_it_stops_then_the_time_then_the_cloud() -> None:
    assert compact_values([1.2] * 20 + [0.0] * 40) == ["til 9:34", "9:34", ""]


def test_a_rain_compact_raining_all_hour_shows_the_band_then_the_cloud() -> None:
    assert compact_values([5.0] * 60) == ["Heavy", ""]


def _pair(mm: list[float]):
    now = TIMES["9:14"]
    return TEMPLATES["rain"].pair(rain_activity(), entity(now, mm), now, TZ, NO_LOGOS)


def test_a_rain_primary_shows_the_terse_head_over_the_band_word_in_its_colour() -> None:
    form = _pair(storm(12))
    assert form.floor == form.need == 2 * P_EDGE + max(measure("In 12 min", P_TITLE, SEMIBOLD),
                                                        measure("Heavy", P_BODY, SEMIBOLD))
    words = [p for p in form.draw(Geometry(300.0, 300.0 + form.need)).prims if isinstance(p, T)]
    assert [(t.s, t.px, t.color) for t in words] == [("In 12 min", P_TITLE, "#f3f3f3"),
                                                     ("Heavy", P_BODY, rain_chart.BAND_HUES["Heavy"])]


def test_a_rain_primary_draws_its_chart_only_with_80_px_to_spare() -> None:
    form = _pair(storm(12))
    gap = 24  # text → chart

    def has_chart(w: float) -> bool:
        return any(isinstance(p, P) for p in form.draw(Geometry(300.0, 300.0 + w)).prims)

    assert has_chart(form.need + gap + rain_chart.MIN_CHART)
    assert not has_chart(form.need + gap + rain_chart.MIN_CHART - 1)

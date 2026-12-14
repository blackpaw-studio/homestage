"""The coarse (15-minute) rain contract: what the probe accepts from a built-in feed, and the minutely cases it leaves be."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from zoneinfo import ZoneInfo

import pytest

from director.activities.model import Activity
from director.activities.probe import RAIN_WET_COARSE, Invalid, Valid, probe, rain_window, resolution, wet_flags
from director.card.header.shapes import T
from director.card.header.templates import rain as rain_template
from director.card.header.templates import rain_chart
from director.ha import EntityData
from tests.test_header_island import TIMES, Ha, header

UTC = timezone.utc
NOW = datetime(2026, 12, 14, 18, 7, tzinfo=UTC)
FIRST = datetime(2026, 12, 14, 18, 0, tzinfo=UTC)  # the bucket `NOW` is in


def activity(entity: str = "weather.rain") -> Activity:
    return Activity(id="rain", name="Rain", enabled=True, entity=entity, template={"type": "rain"})


def buckets(mm: list[float | None], first: datetime = FIRST, step: int = 15) -> list[dict]:
    return [{"datetime": (first + timedelta(minutes=step * i)).isoformat(), "precipitation": v}
            for i, v in enumerate(mm) if v is not None]


def feed(mm: list[float | None], resolution_min: int | None = 15, first: datetime = FIRST, step: int = 15):
    attrs = {"forecast": buckets(mm, first, step)}
    if resolution_min is not None:
        attrs["resolution_min"] = resolution_min
    return EntityData("0", MappingProxyType(attrs), None)


def test_six_buckets_with_the_coarse_marker_are_usable_and_the_same_data_without_it_is_not() -> None:
    mm = [0.0] * 6
    assert probe(activity(), feed(mm), NOW) == Valid(False)
    verdict = probe(activity(), feed(mm, resolution_min=None), NOW)
    assert isinstance(verdict, Invalid)


def test_an_hour_of_buckets_is_the_least_the_coarse_contract_accepts() -> None:
    assert probe(activity(), feed([0.0] * 4), NOW) == Valid(False)
    short = probe(activity(), feed([0.0] * 3), NOW)
    assert isinstance(short, Invalid) and "60" in short.reason


@pytest.mark.parametrize("marker", [True, 15.0, "15", 5, 0])
def test_only_a_strict_integer_fifteen_marks_a_feed_coarse(marker) -> None:
    attrs = MappingProxyType({"resolution_min": marker})
    assert resolution(attrs) == 1
    assert resolution(MappingProxyType({"resolution_min": 15})) == 15
    assert resolution(MappingProxyType({})) == 1


def test_a_bucket_is_wet_from_point_four_mm_an_hour_not_from_the_minutely_threshold() -> None:
    dry = probe(activity(), feed([0.0, RAIN_WET_COARSE - 0.01, 0.0, 0.0]), NOW)
    wet = probe(activity(), feed([0.0, RAIN_WET_COARSE, 0.0, 0.0]), NOW)
    assert dry == Valid(False) and wet == Valid(True)


def test_a_missing_bucket_ends_what_is_known_where_the_feed_goes_quiet() -> None:
    items = [(FIRST + timedelta(minutes=m), 0.0) for m in (0, 15, 45, 60)]  # the 30 min bucket is null
    window = rain_window(items, NOW, step=15)
    assert window.known == 30 - 7  # up to the end of the 15 min bucket: 18:30, 23 minutes after NOW


def test_known_covers_the_last_buckets_full_fifteen_minutes() -> None:
    items = [(FIRST + timedelta(minutes=15 * i), 0.0) for i in range(4)]
    assert rain_window(items, NOW, step=15).known == 60 - 7
    assert rain_window(items, FIRST, step=15).known == 60


def test_a_buckets_value_holds_for_its_whole_quarter_hour() -> None:
    items = [(FIRST, 0.0), (FIRST + timedelta(minutes=15), 2.0), (FIRST + timedelta(minutes=30), 0.0)]
    window = rain_window(items, FIRST, step=15)
    assert window.mm[14] == 0.0 and window.mm[15] == 2.0 and window.mm[29] == 2.0 and window.mm[30] == 0.0
    assert window.known == 45


def test_the_minutely_window_is_unchanged_by_the_step_parameter_default() -> None:
    items = [(FIRST + timedelta(minutes=m), 1.5) for m in range(0, 20)]
    assert rain_window(items, FIRST) == rain_window(items, FIRST, step=1)
    assert rain_window(items, FIRST).known == 20


def test_minutely_data_still_needs_fifty_nine_minutes_and_ignores_the_coarse_threshold() -> None:
    minutely = [{"datetime": (FIRST + timedelta(minutes=i)).isoformat(), "precipitation": 0.3} for i in range(60)]
    entity = EntityData("0", MappingProxyType({"forecast": minutely}), None)
    assert probe(activity("sensor.rain"), entity, FIRST) == Valid(True)  # 0.3 > 0.1 minutely, below the coarse 0.4


def test_the_age_rule_is_unchanged_for_coarse_data() -> None:
    stale = probe(activity(), feed([0.0] * 6, first=FIRST - timedelta(minutes=16)), NOW + timedelta(minutes=9))
    assert isinstance(stale, Invalid) and "stale" in stale.reason


# ---- the template: headline, compact tiers, stepped chart --------------------------------------------------

HERE = ZoneInfo("America/New_York")


def series_of(mm: list[float | None], first: datetime = FIRST) -> tuple[tuple[datetime, float], ...]:
    return tuple((first + timedelta(minutes=15 * i), v) for i, v in enumerate(mm) if v is not None)


def facts_for(mm: list[float | None], now: datetime = NOW, first: datetime = FIRST):
    return rain_template.coarse_facts(series_of(mm, first), now, HERE)


def scene(mm: list[float], at: str = "9:14", clock: bool = False):
    now = TIMES[at]
    ha = Ha(weather__rain=coarse_entity(now, mm))
    return header(activity(), ha=ha, clock=clock).pose(now, None), now


def island_texts(pose) -> list[str]:
    return [p.s for p in pose.island.content.prims if isinstance(p, T)]


def coarse_entity(now: datetime, mm: list[float]) -> EntityData:
    """A built-in feed at `now`: its first bucket is the quarter hour `now` is in."""
    return feed(mm, first=now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0))


def test_before_the_rain_the_headline_names_the_first_wet_bucket_on_the_grid_and_never_counts_down() -> None:
    facts = facts_for([0.0, 0.0, 1.2, 0.5])  # NOW 18:07 UTC = 1:07 PM New York; the wet bucket starts 18:30
    heads = rain_template.coarse_heads(facts)
    assert heads.long == "Rain around 1:30" and heads.short == "Rain around 1:30" and heads.terse == "Around 1:30"


def test_while_it_rains_the_headline_says_now_and_until_when_the_first_dry_bucket_starts() -> None:
    facts = facts_for([1.2, 1.2, 0.0, 0.0])
    heads = rain_template.coarse_heads(facts)
    assert (heads.long, heads.short, heads.terse) == ("Raining now, til 1:30", "Raining til 1:30", "Til 1:30")


def test_rain_with_no_dry_bucket_in_the_feed_has_no_stop_time() -> None:
    heads = rain_template.coarse_heads(facts_for([1.2, 1.2, 1.2, 1.2]))
    assert (heads.long, heads.short, heads.terse) == ("Raining now", "Raining now", "Raining")


def test_a_dry_hour_says_so_and_a_feed_that_sees_less_says_how_far() -> None:
    assert rain_template.coarse_heads(facts_for([0.0] * 4, now=FIRST)).long == "Dry for the next hour"
    assert rain_template.coarse_heads(facts_for([0.0] * 3, now=FIRST)).long == "Dry for the next 45 min"


def test_a_bucket_just_under_point_four_is_dry_and_point_four_is_wet_in_the_headline() -> None:
    assert facts_for([0.0, RAIN_WET_COARSE - 0.01, 0.0, 0.0]).start is None
    assert rain_template.coarse_heads(facts_for([0.0, RAIN_WET_COARSE, 0.0, 0.0])).long == "Rain around 1:15"


def lines_of(mm: list[float]) -> str:
    facts = facts_for(mm)
    return "".join(text for text, _ in rain_template.coarse_body(facts))


def test_the_body_is_the_band_alone_when_the_peak_is_the_first_wet_bucket_or_the_one_raining_now() -> None:
    assert lines_of([0.0, 1.2, 0.5, 0.0]) == "Moderate"  # peak is the first wet bucket
    assert lines_of([2.0, 1.5, 0.0, 0.0]) == "Moderate"  # raining, and no heavier band follows


def test_the_body_names_the_peak_bucket_when_it_comes_after_the_first_wet_one() -> None:
    soon = facts_for([0.0, 0.5, 2.0, 0.5])
    assert (soon.level, soon.peak_at) == ("Moderate", "1:30")
    assert lines_of([0.0, 0.5, 2.0, 0.5]) == "Moderate by 1:30"
    assert lines_of([0.5, 5.0, 0.0, 0.0]) == "Heavy by 1:15"  # raining now, and it gets heavier


def test_the_body_says_all_hour_when_it_rains_through_everything_the_feed_covers() -> None:
    assert lines_of([0.8] * 6) == "Light all hour"
    assert lines_of([0.8, 0.8, 0.8, 0.0, 0.8, 0.8]) == "Light"  # it stops: not all hour
    short = rain_template.coarse_body(facts_for([0.8] * 3))
    assert "".join(t for t, _ in short) == "Light"  # a feed that sees under an hour claims no hour


def test_the_minutely_body_still_says_now_and_by() -> None:
    now = rain_template.body(rain_template.RainFacts(0, None, 60, "Light", None))
    assert "".join(t for t, _ in now) == "Light now"


def test_the_wet_start_is_a_wall_clock_across_a_dst_change() -> None:
    now = datetime(2026, 3, 8, 6, 50, tzinfo=UTC)  # 1:50 AM EST; the clocks jump to 3:00 at 07:00 UTC
    first = datetime(2026, 3, 8, 6, 45, tzinfo=UTC)
    facts = rain_template.coarse_facts(series_of([0.0, 0.0, 1.0, 1.0], first), now, HERE)
    assert facts.start_at == "3:15"  # 07:15 UTC is 3:15 AM EDT, not 2:15


def test_the_compact_values_follow_the_same_tiers_without_a_countdown() -> None:
    values = rain_template.coarse_compact_values
    assert values(facts_for([0.0, 0.0, 1.2, 0.5])) == ("1:30",)
    assert values(facts_for([1.2, 1.2, 0.0, 0.0])) == ("til 1:30", "1:30")
    assert values(facts_for([1.2, 1.2, 1.2, 1.2])) == ("Moderate",)
    assert values(facts_for([0.0] * 4)) == ()


def test_no_coarse_string_counts_down_in_minutes() -> None:
    cases = ([0.0, 0.0, 1.2, 0.5], [1.2, 1.2, 0.0, 0.0], [1.2] * 4, [0.0] * 4)
    strings = []
    for mm in cases:
        facts = facts_for(mm, now=FIRST)
        heads = rain_template.coarse_heads(facts)
        strings += [heads.long, heads.short, heads.terse, *rain_template.coarse_compact_values(facts),
                    *(text for text, _ in rain_template.body(facts))]
    assert strings and not any("min" in s or re.search(r"\d+m\b", s) for s in strings)


def test_the_island_shows_the_coarse_headline_for_a_built_in_feed_and_the_chart_is_stepped() -> None:
    pose, _ = scene([0.0, 0.0, 1.2, 0.5, 0.0, 0.0])
    title = island_texts(pose)[0]
    assert title in {"Rain around 9:30", "Around 9:30"}
    assert not any(re.search(r"in \d+ min", t) for t in island_texts(pose))


def test_a_dry_coarse_feed_draws_no_island() -> None:
    pose, _ = scene([0.0] * 6)
    assert pose.island is None


def test_the_stepped_outline_has_one_flat_run_per_bucket_with_vertical_edges() -> None:
    mm = [1.0] * 8 + [3.0] * 15 + [0.0] * 15 + [2.0] * 15 + [5.0] * 7  # the current bucket's remainder, three, the tail
    curve = rain_chart.step_curve(mm, 60, 0.0, 600.0, 0.0, 300.0)
    flat = [(a, b) for a, b in zip(curve[::2], curve[1::2])]
    assert len(flat) == 5 and all(a[1] == b[1] and a[0] < b[0] for a, b in flat)
    assert all(a[0] == b[0] for a, b in zip(curve[1::2], curve[2::2]))  # the edge between steps is vertical
    assert curve[0][0] == 0.0 and curve[-1][0] == 600.0


def test_a_stepped_chart_differs_from_the_smoothed_one_and_still_draws() -> None:
    mm = [0.0] * 15 + [2.0] * 15 + [0.5] * 15 + [0.0] * 15
    smooth = rain_chart.chart(mm, 0, 400, 0, 100, 120)
    stepped = rain_chart.chart(mm, 0, 400, 0, 100, 120, stepped=True)
    assert stepped.area and stepped.area != smooth.area and stepped.labels == smooth.labels


def test_the_coarse_pair_paints_the_pinned_frame() -> None:
    from tests.header_pin import COARSE_PAIR_KEY, coarse_pair_digest, load

    assert coarse_pair_digest() == load()["static"][COARSE_PAIR_KEY]


def minutely(mm: list[float], first: datetime = FIRST) -> EntityData:
    return feed(mm + [0.0] * (60 - len(mm)), resolution_min=None, first=first, step=1)


def test_wet_flags_use_the_minutely_threshold_for_a_minutely_feed():
    flags = wet_flags(minutely([0.1, 0.11, 0.0]).attributes, FIRST)
    assert flags is not None and len(flags) == 60 and flags[:3] == (False, True, False)


def test_wet_flags_use_the_coarse_threshold_for_a_coarse_feed_and_hold_a_bucket_for_fifteen_minutes():
    flags = wet_flags(feed([0.39, RAIN_WET_COARSE, 0.0, 0.0]).attributes, FIRST)
    assert flags is not None
    assert not any(flags[:15]) and all(flags[15:30]) and not any(flags[30:])


def test_wet_flags_are_none_for_unusable_data_and_cover_only_what_is_known():
    assert wet_flags(minutely([1.0]).attributes, FIRST + timedelta(minutes=16)) is None  # stale
    assert wet_flags(feed([0.0] * 3).attributes, FIRST) is None  # short
    assert wet_flags({}, FIRST) is None


def test_wet_flags_stop_at_the_known_minutes():
    # A gap longer than the hold ends what is known where it starts: the wet minutes after it are not read.
    points = [0.0] * 30 + [None] * 15 + [1.0] * 15
    flags = wet_flags(feed(points, resolution_min=None, step=1).attributes, FIRST)
    assert flags == (False,) * 30

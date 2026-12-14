"""The coarse (15-minute) rain contract: what the probe accepts from a built-in feed, and the minutely cases it leaves be."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest

from director.activities.model import Activity
from director.activities.probe import RAIN_WET_COARSE, Invalid, Valid, probe, rain_window, resolution
from director.ha import EntityData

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

"""Card field values: hidden states, timestamps as local time + relative, units."""

from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from zoneinfo import ZoneInfo

import pytest

from director.card.format import field_value, is_instant, minutes_left, percent_value, span, wall_clock
from director.ha import EntityData

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)  # 7:30 PM in New York


def entity(state: str, **attributes) -> EntityData:
    return EntityData(state, MappingProxyType(attributes))


def ts(delta: timedelta) -> str:
    return (NOW + delta).isoformat()


def stamp(delta: timedelta) -> EntityData:
    return entity(ts(delta), device_class="timestamp")


@pytest.mark.parametrize("state", ["unknown", "unavailable", "", "   "])
def test_hidden_states_give_none(state):
    assert field_value(entity(state), None, NOW, NY) is None


def test_a_missing_entity_or_attribute_gives_none():
    assert field_value(None, None, NOW, NY) is None
    assert field_value(entity("on"), "eta", NOW, NY) is None
    assert field_value(entity("on", eta=None), "eta", NOW, NY) is None
    assert field_value(entity("on", eta="unavailable"), "eta", NOW, NY) is None


@pytest.mark.parametrize("value", [{"a": 1}, [1, 2], ("x",)])
def test_a_non_scalar_attribute_gives_none(value):
    assert field_value(entity("on", thing=value), "thing", NOW, NY) is None


@pytest.mark.parametrize(
    ("delta", "expected"),
    [
        (timedelta(minutes=12), "7:42 PM · in 12 min"),
        (timedelta(minutes=-3), "7:27 PM · 3 min ago"),
        (timedelta(seconds=40), "7:30 PM · now"),
        (timedelta(seconds=-59), "7:29 PM · now"),
        (timedelta(hours=1, minutes=5), "8:35 PM · in 1 h 5 min"),
        (timedelta(hours=2), "9:30 PM · in 2 h"),
        (timedelta(hours=-1, minutes=-30), "6:00 PM · 1 h 30 min ago"),
        (timedelta(hours=5), "12:30 AM · in 5 h"),
        (timedelta(hours=-7, minutes=-30), "12:00 PM · 7 h 30 min ago"),
    ],
)
def test_timestamp_states_render_local_time_and_relative_time(delta, expected):
    assert field_value(stamp(delta), None, NOW, NY) == expected


def test_relative_minutes_round_to_the_nearest():
    assert field_value(stamp(timedelta(minutes=11, seconds=40)), None, NOW, NY).endswith("in 12 min")
    assert field_value(stamp(timedelta(minutes=11, seconds=20)), None, NOW, NY).endswith("in 11 min")


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc), "1:30 AM"),  # EDT, before fall back
        (datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc), "1:30 AM"),  # EST, after
        (datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc), "3:30 AM"),  # spring forward: 2 AM skipped
    ],
)
def test_local_time_is_right_across_dst_boundaries(utc, expected):
    value = field_value(entity(utc.isoformat(), device_class="timestamp"), None, utc, NY)
    assert value == f"{expected} · now"


def test_an_unparseable_timestamp_renders_raw():
    assert field_value(entity("soon", device_class="timestamp"), None, NOW, NY) == "soon"


def test_iso_strings_with_an_offset_get_the_time_format_in_attributes_and_states():
    eta = (NOW + timedelta(minutes=12)).astimezone(NY).isoformat()
    assert field_value(entity("on", eta=eta), "eta", NOW, NY) == "7:42 PM · in 12 min"
    assert field_value(entity(ts(timedelta(minutes=12))), None, NOW, NY) == "7:42 PM · in 12 min"
    assert field_value(entity("on", eta="2026-12-06T00:42:00Z"), "eta", NOW, NY) == "7:42 PM · in 12 min"


def test_iso_strings_without_an_offset_stay_raw():
    assert field_value(entity("2026-12-06T00:42:00"), None, NOW, NY) == "2026-12-06T00:42:00"
    assert field_value(entity("2026-12-06"), None, NOW, NY) == "2026-12-06"


def test_state_values_carry_their_unit():
    assert field_value(entity("1.6", unit_of_measurement="km"), None, NOW, NY) == "1.6 km"
    assert field_value(entity("45", unit_of_measurement="%"), None, NOW, NY) == "45%"
    assert field_value(entity("21.5", unit_of_measurement="°C"), None, NOW, NY) == "21.5 °C"
    assert field_value(entity("Picked up"), None, NOW, NY) == "Picked up"


def test_attribute_values_ignore_the_entity_unit_and_render_raw():
    data = entity("1.6", unit_of_measurement="km", stops=3, ratio=0.5, driver="  Sam ")
    assert field_value(data, "stops", NOW, NY) == "3"
    assert field_value(data, "ratio", NOW, NY) == "0.5"
    assert field_value(data, "driver", NOW, NY) == "Sam"


def test_values_are_one_line():
    assert field_value(entity("Gate code\n4471"), None, NOW, NY) == "Gate code 4471"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("in_the_works", "In the works"), ("not_home", "Not home"), ("a1_b2", "A1 b2")],
)
def test_snake_case_codes_are_humanized_in_states_and_attributes(raw, expected):
    assert field_value(entity(raw), None, NOW, NY) == expected
    assert field_value(entity("x", status=raw), "status", NOW, NY) == expected


@pytest.mark.parametrize(
    "raw",
    ["Sample Pizzeria", "delivered", "22", "0042", "Picked_Up", "foo-bar_baz", "_lead", "1_a"],
)
def test_other_values_are_shown_unchanged(raw):
    assert field_value(entity(raw), None, NOW, NY) == raw


def test_humanizing_leaves_timestamps_and_units_alone():
    assert field_value(stamp(timedelta(minutes=12)), None, NOW, NY) == "7:42 PM · in 12 min"
    assert field_value(entity("1.6", unit_of_measurement="km"), None, NOW, NY) == "1.6 km"


def test_a_field_is_an_instant_only_when_its_value_shows_as_a_clock_time():
    assert is_instant(stamp(timedelta(minutes=12)), None)
    assert is_instant(entity("on", eta=ts(timedelta(minutes=12))), "eta")
    assert not is_instant(entity("soon", device_class="timestamp"), None)  # unparseable: shown raw
    assert not is_instant(entity("2026-12-06T00:42:00"), None)  # no offset: shown raw
    assert not is_instant(entity("Picked up"), None)
    assert not is_instant(entity("unavailable", device_class="timestamp"), None)
    assert not is_instant(None, None)


@pytest.mark.parametrize(("utc", "expected"), [
    (datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc), "7:30"),
    (datetime(2026, 12, 6, 5, 5, tzinfo=timezone.utc), "12:05"),  # just past midnight in New York
    (datetime(2026, 12, 6, 17, 0, 59, tzinfo=timezone.utc), "12:00"),  # noon, seconds dropped
])
def test_the_wall_clock_is_h_mm_in_the_directors_zone(utc, expected):
    assert wall_clock(utc, NY) == expected


@pytest.mark.parametrize("state, unit, expected", [("18", "min", 18.0), ("18", None, 18.0), ("7.5", "min", 7.5),
                                                   ("18", "s", None), ("18", "h", None), ("-3", "min", None),
                                                   ("nan", "min", None), ("inf", None, None), ("4294967295", "min", None),
                                                   ("10080", "min", 10080.0), ("10081", "min", None), ("abc", None, None),
                                                   ("unavailable", "min", None)])
def test_minutes_left_reads_a_finite_number_of_minutes(state, unit, expected):
    attrs = {"unit_of_measurement": unit} if unit else {}
    assert minutes_left(entity(state, **attrs), None) == expected


def test_minutes_left_reads_an_attribute_and_hides_a_missing_one():
    assert minutes_left(entity("on", remaining="18"), "remaining") == 18.0
    assert minutes_left(entity("on"), "remaining") is None
    assert minutes_left(None, None) is None


@pytest.mark.parametrize("state, expected", [("45", 45.0), ("0", 0.0), ("100", 100.0), ("45.5", 45.5), ("101", None),
                                             ("-1", None), ("nan", None), ("inf", None), ("high", None),
                                             ("unknown", None)])
def test_percent_value_reads_a_number_from_0_to_100(state, expected):
    assert percent_value(entity(state), None) == expected


@pytest.mark.parametrize("seconds, expected", [(0, "0 min"), (18 * 60, "18 min"), (60 * 60, "1 h"),
                                               (65 * 60, "1 h 5 min"), (125 * 60, "2 h 5 min")])
def test_span_is_hours_and_minutes(seconds, expected):
    assert span(seconds) == expected

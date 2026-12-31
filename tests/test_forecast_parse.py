"""Open-Meteo's forecast and air quality replies: the URLs, the code table and the parsing. Invented coordinates."""

import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from director.weather.conditions import condition
from director.weather.fetch import air_url, forecast_url
from director.weather.forecast import parse_air, parse_forecast
from director.weather.parse import WeatherParseError

ZONE = ZoneInfo("America/Chicago")
FIXTURES = Path(__file__).parent / "fixtures" / "weather"


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def parse(doc: dict, sun=lambda day: (None, None)):
    return parse_forecast(json.dumps(doc).encode(), ZONE, sun)


def hour_at(forecast, stamp: int):
    return next(h for h in forecast.hours if h.start.timestamp() == stamp)


@pytest.mark.parametrize("url", [forecast_url(41.123456, -100.987654), air_url(41.123456, -100.987654)])
def test_a_url_carries_rounded_coordinates_and_no_zone_name(url):
    assert "latitude=41.1235" in url and "longitude=-100.9877" in url
    assert "Chicago" not in url


def test_the_forecast_url_asks_for_unix_times_in_the_places_own_days():
    url = forecast_url(41.0, -100.0)

    assert "timeformat=unixtime" in url and "timezone=auto" in url and "forecast_days=4" in url


@pytest.mark.parametrize(("code", "is_day", "word", "icon", "wet"), [
    (0, True, "Clear", "sun", None),
    (0, False, "Clear", "moon", None),
    (2, True, "Partly cloudy", "partly", None),
    (3, False, "Cloudy", "cloud", None),
    (48, True, "Fog", "fog", None),
    (63, True, "Rain", "rain", "rain"),
    (81, True, "Showers", "rain", "rain"),
    (75, True, "Snow", "snow", "snow"),
    (86, True, "Snow showers", "snow", "snow"),
    (95, True, "Storms", "storm", "storm"),
    (42, True, None, None, None),
    (None, True, None, None, None),
])
def test_a_weather_code_has_a_word_an_icon_and_a_wet_kind(code, is_day, word, icon, wet):
    got = condition(code, is_day)

    assert (got.word, got.icon, got.wet) == (word, icon, wet)


def test_a_reply_becomes_current_weather_and_four_days_in_the_homes_zone():
    got = parse(load("forecast"))

    assert (got.temp_c, got.code, got.is_day) == (8.6, 3, True)
    assert [d.date for d in got.days] == [date(2027, 3, n) for n in (1, 2, 3, 4)]
    assert (got.days[3].high_c, got.days[3].low_c, got.days[2].uv_max) == (12.5, -11.0, 8.2)
    assert got.hours[0].start == datetime(2027, 3, 1, tzinfo=ZONE)
    assert got.hours[0].temp_c == -4.0


def test_an_hours_rain_chance_and_code_come_from_the_row_that_ends_it():
    doc = load("forecast")
    times = doc["hourly"]["time"]

    got = hour_at(parse(doc), times[15])

    assert got.temp_c == doc["hourly"]["temperature_2m"][15]
    assert got.rain_pct == doc["hourly"]["precipitation_probability"][16]
    assert got.code == doc["hourly"]["weather_code"][16]


def test_the_last_hour_has_a_temperature_but_nothing_that_ends_it():
    last = parse(load("forecast")).hours[-1]

    assert last.temp_c is not None and last.rain_pct is None and last.code is None


def test_a_missing_row_is_not_filled_in_from_the_next_one():
    doc = load("forecast")
    before_gap = doc["hourly"]["time"][9]
    for values in doc["hourly"].values():
        del values[10]

    got = hour_at(parse(doc), before_gap)

    assert got.rain_pct is None and got.code is None


def test_sunrise_and_sunset_come_from_the_given_sun():
    rise = datetime(2027, 3, 1, 6, 40, tzinfo=ZONE)

    got = parse(load("forecast"), sun=lambda day: (rise, None) if day.day == 1 else (None, None))

    assert (got.days[0].sunrise, got.days[0].sunset) == (rise, None)
    assert (got.days[1].sunrise, got.days[1].sunset) == (None, None)


def test_a_reply_across_the_fall_dst_change_keeps_four_distinct_correct_dates():
    got = parse(load("forecast_dst"))

    assert [d.date for d in got.days] == [date(2027, 11, n) for n in (6, 7, 8, 9)]


def test_the_repeated_hour_stays_in_order():
    doc = load("forecast_dst")
    doc["hourly"] = {key: values[::-1] for key, values in doc["hourly"].items()}

    hours = parse(doc).hours

    stamps = [h.start.timestamp() for h in hours]
    assert stamps == sorted(stamps) and len(set(stamps)) == len(stamps)
    repeated = [h for h in hours if (h.start.day, h.start.hour) == (7, 1)]
    assert [h.start.utcoffset().total_seconds() / 3600 for h in repeated] == [-5, -6]
    assert repeated[1].start.timestamp() - repeated[0].start.timestamp() == 3600


@pytest.mark.parametrize("field", ["temperature_2m", "precipitation_probability", "weather_code"])
def test_a_null_hourly_value_drops_only_that_value(field):
    doc = load("forecast")
    doc["hourly"][field][16] = None
    whole = parse(load("forecast"))

    got = parse(doc)

    changed = [(a, b) for a, b in zip(whole.hours, got.hours) if a != b]
    assert len(changed) == 1 and len(got.hours) == len(whole.hours)
    assert sum(x != y for x, y in zip(vars(changed[0][0]).values(), vars(changed[0][1]).values())) == 1


def test_missing_optional_values_are_none():
    doc = load("forecast")
    del doc["current"]["weather_code"]
    doc["daily"]["weather_code"][0] = None
    del doc["daily"]["uv_index_max"]

    got = parse(doc)

    assert got.code is None and got.days[0].code is None and got.days[0].uv_max is None


def _without(path: str):
    def change(doc: dict) -> None:
        block, key = path.split(".")
        del doc[block][key]
    return change


def _set(path: str, value):
    def change(doc: dict) -> None:
        block, key = path.split(".")
        doc[block][key] = value
    return change


@pytest.mark.parametrize("change", [
    _without("current.temperature_2m"),
    _set("current.temperature_2m", float("nan")),
    _without("daily.temperature_2m_max"),
    _set("daily.temperature_2m_min", [1.0, None, 1.0, 1.0]),
    _set("daily.time", []),
    _set("daily.time", [0] * 30),
    _set("hourly.time", [0] * 500),
    _set("hourly.weather_code", [0]),
    _set("hourly.time", [10 ** 20] * 96),
])
def test_an_unusable_forecast_raises(change):
    doc = load("forecast")
    change(doc)

    with pytest.raises(WeatherParseError):
        parse(doc)


@pytest.mark.parametrize("body", [b"<html>", b"[]", b"{}"])
def test_a_body_that_is_not_the_reply_raises(body):
    with pytest.raises(WeatherParseError):
        parse_forecast(body, ZONE, lambda day: (None, None))
    with pytest.raises(WeatherParseError):
        parse_air(body)


def test_the_air_reply_gives_the_us_index():
    assert parse_air((FIXTURES / "air_quality.json").read_bytes()) == 62


@pytest.mark.parametrize("value", [None, -1, "62", True])
def test_a_bad_air_index_raises(value):
    with pytest.raises(WeatherParseError):
        parse_air(json.dumps({"current": {"us_aqi": value}}).encode())

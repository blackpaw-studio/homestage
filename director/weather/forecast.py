"""Open-Meteo's forecast and air quality replies, as the briefing card reads them. Temperatures stay in °C.

A reply uses one UTC offset throughout and ignores DST changes, so after a change a daily stamp can land at 23:00 the
day before: a daily entry's date is taken from half a day past its stamp. An hour's rain chance and weather code
describe the hour *preceding* their row, so the hour starting at a row takes them from the row an hour later.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from director.ha import EntityData
from director.weather.conditions import condition
from director.weather.parse import WeatherParseError, _instant, _json, _timestamp

MAX_HOURS = 200  # a request asks for 96
MAX_DAYS = 10  # a request asks for 4
HOUR_S = 3600
HALF_DAY_S = 12 * HOUR_S
UNKNOWN_CONDITION = "other"

# The day's sunrise and sunset, each None when the sun doesn't cross the horizon.
SunTimes = Callable[[dt.date], tuple[dt.datetime | None, dt.datetime | None]]


@dataclass(frozen=True)
class Hour:
    start: dt.datetime
    temp_c: float | None
    rain_pct: int | None
    code: int | None


@dataclass(frozen=True)
class Day:
    date: dt.date
    code: int | None
    high_c: float
    low_c: float
    uv_max: float | None
    sunrise: dt.datetime | None
    sunset: dt.datetime | None


@dataclass(frozen=True)
class Forecast:
    temp_c: float
    code: int | None
    is_day: bool
    hours: tuple[Hour, ...]
    days: tuple[Day, ...]


def _number(raw: object) -> float | None:
    if not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return None
    try:
        value = float(raw)  # a huge integer overflows here
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def _whole(raw: object) -> int | None:
    value = _number(raw)
    return None if value is None or value < 0 else round(value)


def _required(raw: object, what: str) -> float:
    value = _number(raw)
    if value is None:
        raise WeatherParseError(f"the reply has no {what}")
    return value


def _block(doc: object, name: str) -> Mapping:
    block = doc.get(name) if isinstance(doc, Mapping) else None
    if not isinstance(block, Mapping):
        raise WeatherParseError(f"the reply has no {name} block")
    return block


def _rows(block: Mapping, limit: int, keys: tuple[str, ...]) -> list[dict]:
    """A block's parallel lists as one mapping per time. A list that is absent altogether reads as all nulls."""
    times = block.get("time")
    if not isinstance(times, list) or not times or len(times) > limit:
        raise WeatherParseError("the reply has no times, or too many")
    columns = {"time": times, **{key: block.get(key, [None] * len(times)) for key in keys}}
    if any(not isinstance(column, list) or len(column) != len(times) for column in columns.values()):
        raise WeatherParseError("the reply's lists don't line up")
    return [dict(zip(columns, values)) for values in zip(*columns.values())]


def _stamp(row: Mapping) -> int:
    stamp = _timestamp(row["time"])
    if stamp is None:
        raise WeatherParseError("a row has no time")
    return stamp


def _hours(block: Mapping, tz: dt.tzinfo) -> tuple[Hour, ...]:
    keys = ("temperature_2m", "precipitation_probability", "weather_code")
    rows = {_stamp(row): row for row in _rows(block, MAX_HOURS, keys)}

    def hour(stamp: int) -> Hour:
        ending = rows.get(stamp + HOUR_S, {})
        return Hour(_instant(stamp, tz), _number(rows[stamp].get("temperature_2m")),
                    _whole(ending.get("precipitation_probability")), _whole(ending.get("weather_code")))

    return tuple(hour(stamp) for stamp in sorted(rows))


def _days(block: Mapping, tz: dt.tzinfo, sun: SunTimes) -> tuple[Day, ...]:
    keys = ("weather_code", "temperature_2m_max", "temperature_2m_min", "uv_index_max")

    def day(row: Mapping) -> Day:
        date = _instant(_stamp(row) + HALF_DAY_S, tz).date()
        return Day(date, _whole(row.get("weather_code")), _required(row.get("temperature_2m_max"), "daily high"),
                   _required(row.get("temperature_2m_min"), "daily low"), _number(row.get("uv_index_max")),
                   *sun(date))

    return tuple(sorted((day(row) for row in _rows(block, MAX_DAYS, keys)), key=lambda d: d.date))


def parse_forecast(body: bytes, tz: dt.tzinfo, sun: SunTimes) -> Forecast:
    """A bad hourly value drops only itself; without the current temperature or every day's high and low the reply is
    a `WeatherParseError`."""
    doc = _json(body)
    current = _block(doc, "current")
    return Forecast(_required(current.get("temperature_2m"), "current temperature"),
                    _whole(current.get("weather_code")), current.get("is_day") != 0,
                    _hours(_block(doc, "hourly"), tz), _days(_block(doc, "daily"), tz, sun))


def parse_air(body: bytes) -> int:
    index = _whole(_block(_json(body), "current").get("us_aqi"))
    if index is None:
        raise WeatherParseError("the reply has no air quality index")
    return index


def forecast_data(forecast: Forecast) -> EntityData:
    """`briefing.forecast`: the state is the current condition's icon key."""
    state = condition(forecast.code, forecast.is_day).icon or UNKNOWN_CONDITION
    return EntityData(state, MappingProxyType({"forecast": forecast}))


def air_data(us_aqi: int) -> EntityData:
    """`briefing.air_quality`."""
    return EntityData(str(us_aqi), MappingProxyType({"us_aqi": us_aqi}))

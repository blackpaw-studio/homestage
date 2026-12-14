"""Open-Meteo and Pirate Weather replies reduced to `(bucket start, mm/h)` points in the home's time zone.

Open-Meteo's `minutely_15` precipitation is the total of the 15 minutes *before* its timestamp, so a step is
stamped at its start (the label minus 15 minutes) and its total becomes an hourly rate. Pirate Weather reports a
rate for each minute, stamped at that minute.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from datetime import datetime, tzinfo
from typing import Any

OM_STEP_S = 15 * 60
OM_STEPS_PER_HOUR = 4
MAX_POINTS = 200  # a request asks for 9 steps or about 60 minutes; more is not the reply that was asked for

Point = tuple[datetime, float]


class WeatherParseError(Exception):
    """The body is not the reply that was asked for."""


def _json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise WeatherParseError("the reply is not JSON") from None


def _timestamp(raw: object) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else None


def _rate(raw: object) -> float | None:
    """A finite, non-negative amount; None for a null, a bad value or a negative one (a step that says nothing)."""
    if not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return None
    try:
        amount = float(raw)  # a huge integer overflows here
    except OverflowError:
        return None
    return amount if math.isfinite(amount) and amount >= 0 else None


def _instant(stamp: int, tz: tzinfo) -> datetime:
    """A unix time in the home's zone; one the platform cannot represent (milliseconds, a huge integer) is not the
    reply that was asked for."""
    try:
        return datetime.fromtimestamp(stamp, tz)
    except (ValueError, OverflowError, OSError):
        raise WeatherParseError("a time is out of range") from None


def _in_time_order(points: list[Point]) -> tuple[Point, ...]:
    """By instant: two datetimes sharing a tzinfo compare by wall clock, which puts the repeated hour of a fall-back
    day out of order."""
    return tuple(sorted(points, key=lambda p: p[0].timestamp()))


def parse_open_meteo(body: bytes, tz: tzinfo) -> tuple[Point, ...]:
    """The steps in a `minutely_15` reply: stamped at their start, in mm/h, in time order. A step with a bad amount is
    skipped; a bad time makes the whole reply a `WeatherParseError`."""
    doc = _json(body)
    block = doc.get("minutely_15") if isinstance(doc, Mapping) else None
    times = block.get("time") if isinstance(block, Mapping) else None
    amounts = block.get("precipitation") if isinstance(block, Mapping) else None
    if not isinstance(times, list) or not isinstance(amounts, list) or len(times) != len(amounts):
        raise WeatherParseError("the reply has no minutely_15 precipitation")
    if len(times) > MAX_POINTS:
        raise WeatherParseError("the reply has too many steps")
    points = []
    for raw_time, raw_mm in zip(times, amounts):
        label = _timestamp(raw_time)
        if label is None:
            raise WeatherParseError("a step has no time")
        at = _instant(label - OM_STEP_S, tz)
        mm = _rate(raw_mm)
        hourly = mm * OM_STEPS_PER_HOUR if mm is not None else None
        if hourly is not None and math.isfinite(hourly):  # 1e308 is finite until it is scaled
            points.append((at, hourly))
    return _in_time_order(points)


def parse_pirate(body: bytes, tz: tzinfo) -> tuple[Point, ...]:
    """The minutes in a `minutely.data` list: mm/h as given, null minutes skipped, in time order."""
    doc = _json(body)
    block = doc.get("minutely") if isinstance(doc, Mapping) else None
    data = block.get("data") if isinstance(block, Mapping) else None
    if not isinstance(data, list) or not all(isinstance(m, Mapping) for m in data):
        raise WeatherParseError("the reply has no minutely data")
    if len(data) > MAX_POINTS:
        raise WeatherParseError("the reply has too many minutes")
    points = []
    for minute in data:
        stamp = _timestamp(minute.get("time"))
        if stamp is None:
            raise WeatherParseError("a minute has no time")
        at = _instant(stamp, tz)
        mm = _rate(minute.get("precipIntensity"))
        if mm is not None:
            points.append((at, mm))
    return _in_time_order(points)

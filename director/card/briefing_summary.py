"""The briefing card's one line about the day, by fixed rules: the first that matches wins.

Pure: the forecast, the air quality index and whether the day is free in; the wordings out, fullest first, so a
layout with too little room can take a shorter one instead of cutting it. Temperatures are compared as the whole
numbers the card shows, so the line and the numbers never disagree.
"""

from __future__ import annotations

import math
from datetime import datetime, tzinfo
from typing import Literal, NamedTuple

from director.card.format import short_time
from director.weather.conditions import RAIN, SNOW, STORM, condition
from director.weather.forecast import Day, Forecast, Hour

Unit = Literal["fahrenheit", "celsius"]

AIR_UNHEALTHY = 150  # US index: above this
WET_PCT = 50
UV_STRONG = 8
FREEZING_C = 0.0
FREE_DAY = "nothing planned"


class Extremes(NamedTuple):
    hot: int
    cold: int


EXTREMES = {"fahrenheit": Extremes(90, 20), "celsius": Extremes(32, -7)}
FEELS = ((5.0, "cold"), (13.0, "cool"), (24.0, "mild"))  # today's high, °C: below this
WARM = "warm"
FALLING = {RAIN: "Rain", SNOW: "Snow", STORM: "Storms"}
ADJECTIVES = {"Fog": "Foggy"}


def whole(value: float) -> int:
    return math.floor(value + 0.5)


def degrees(temp_c: float, unit: Unit) -> int:
    """The whole number shown for a temperature."""
    return whole(in_unit(temp_c, unit))


def in_unit(temp_c: float, unit: Unit) -> float:
    return temp_c * 9 / 5 + 32 if unit == "fahrenheit" else temp_c


def day_of(forecast: Forecast, now: datetime, tz: tzinfo) -> Day | None:
    """Today's entry, by date: the forecast may be from before midnight."""
    today = now.astimezone(tz).date()
    return next((d for d in forecast.days if d.date == today), None)


def hours_of_today(forecast: Forecast, now: datetime, tz: tzinfo) -> tuple[Hour, ...]:
    today = now.astimezone(tz).date()
    return tuple(h for h in forecast.hours if h.start.astimezone(tz).date() == today)


def has_set(today: Day | None, now: datetime) -> bool:
    """Whether today's sun is known to be down for the night, which makes heat and UV old news."""
    return today is not None and today.sunset is not None and now.timestamp() >= today.sunset.timestamp()


def summary(forecast: Forecast | None, aqi: int | None, free_day: bool, unit: Unit, now: datetime,
            tz: tzinfo) -> tuple[str, ...]:
    """`free_day`: no events are left and every calendar loaded. Empty when there is nothing to say."""
    if aqi is not None and aqi > AIR_UNHEALTHY:
        return ("Unhealthy air, limit time outside",)
    if forecast is None:
        return (FREE_DAY.capitalize(),) if free_day else ()
    today = day_of(forecast, now, tz)
    sun_is_up = not has_set(today, now)
    return (_falling(forecast, now, tz) or _extreme(today, unit, sun_is_up) or (_strong_sun(today) if sun_is_up else ())
            or _ordinary(forecast, today, free_day))


def _falling(forecast: Forecast, now: datetime, tz: tzinfo) -> tuple[str, ...]:
    ahead = tuple(h for h in hours_of_today(forecast, now, tz) if h.start.timestamp() > now.timestamp()
                  and h.rain_pct is not None)
    current = condition(forecast.code).wet
    if current is not None:
        return _falling_now(current, ahead, tz)
    first = next((h for h in ahead if h.rain_pct >= WET_PCT), None)
    if first is None:
        return ()
    kind = falling_kind(first)
    text = f"{FALLING[kind]} from {short_time(first.start, tz)}"
    return (text,) if kind == SNOW else (f"{text}, bring an umbrella", text)


def _falling_now(current: str, ahead: tuple[Hour, ...], tz: tzinfo) -> tuple[str, ...]:
    """When it stops or turns into something else, and whether more comes after a dry spell."""
    name = FALLING[current]
    # A likely hour whose code is dry carries on with what is falling.
    end = next((i for i, h in enumerate(ahead)
                if h.rain_pct < WET_PCT or (condition(h.code).wet or current) != current), None)
    if end is None:
        return (f"{name} for the rest of the day",)
    until = f"{name} until {short_time(ahead[end].start, tz)}"
    if ahead[end].rain_pct >= WET_PCT:
        return (f"{until}, then {FALLING[falling_kind(ahead[end])].lower()}",)
    back = next((h for h in ahead[end:] if h.rain_pct >= WET_PCT), None)
    if back is None:
        return (until,)
    kind, when = falling_kind(back), short_time(back.start, tz)
    if kind != current:
        after = FALLING[kind].lower()
        return f"{until}, {after} from {when}", f"{until}, {after} at {when}", f"{name} now, {after} later"
    umbrella = () if kind == SNOW else (f"{name} on and off, bring an umbrella",)
    return f"{until}, again from {when}", f"{until}, again at {when}", *umbrella, f"{name} on and off today"


def falling_kind(hour: Hour) -> str:
    """What a likely wet hour brings. The chance and the code come from different models, so the code can be dry."""
    freezing = hour.temp_c is not None and hour.temp_c <= FREEZING_C
    return condition(hour.code).wet or (SNOW if freezing else RAIN)


def _extreme(today: Day | None, unit: Unit, sun_is_up: bool) -> tuple[str, ...]:
    if today is None:
        return ()
    high, low = degrees(today.high_c, unit), degrees(today.low_c, unit)
    if sun_is_up and high >= EXTREMES[unit].hot:
        return (f"Hot today, high of {high}°",)
    return (f"Very cold, low of {low}°",) if low <= EXTREMES[unit].cold else ()


def _strong_sun(today: Day | None) -> tuple[str, ...]:
    strong = today is not None and today.uv_max is not None and whole(today.uv_max) >= UV_STRONG
    return ("Strong sun, wear sunscreen",) if strong else ()


def _ordinary(forecast: Forecast, today: Day | None, free_day: bool) -> tuple[str, ...]:
    word = condition(forecast.code).word
    sky = ADJECTIVES.get(word, word)
    feel = None if today is None else next((name for below, name in FEELS if today.high_c < below), WARM)
    known = [part for part in (sky, feel) if part]
    if not known:
        return (FREE_DAY.capitalize(),) if free_day else ()
    weather = " and ".join(known).capitalize()
    return (f"{weather}, {FREE_DAY}", f"{known[0].capitalize()}, {FREE_DAY}") if free_day else (weather,)

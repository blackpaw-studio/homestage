"""What a briefing card says: the weather now, the day ahead and the next three days, as strings and whole numbers.

Pure: the three `briefing.*` entities, the picked Home Assistant items and "now" in; `BriefingContent` out. Each part
is left out alone when its source has nothing, and the date is always there. Equal content draws an equal frame. The
layout decides how much of it fits.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo

from director.activities.model import BRIEFING_DAY, WEATHER_AIR, WEATHER_FORECAST
from director.agenda.events import Event, in_progress, unended
from director.briefing.model import DayBriefing
from director.card.briefing_chart import FIRST_HOUR, LAST_HOUR
from director.card.briefing_summary import (
    UV_STRONG, Unit, day_of, degrees, falling_kind, has_set, hours_of_today, in_unit, summary, whole,
)
from director.card.format import clock_time, field_value, instant, raw_text
from director.card.render import HaView
from director.ha import EntityData
from director.rules import BriefingItem, Card
from director.weather.conditions import SNOW, condition
from director.weather.forecast import Day, Forecast

HOUR_S = 3600
RAIN_SHOWN_PCT = 30
AIR_SHOWN = 100  # US index: above this
AIR_WORDS = ((150, "Poor"), (200, "Unhealthy"), (300, "Very unhealthy"))  # up to this index
AIR_WORST = "Hazardous"
UV_EXTREME = 11
DAYS_AHEAD = 3
WEEK = 7  # days: from here on a weekday's name would be ambiguous
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
MIN_CHART_POINTS = 2
ALL_DAY = "All day"


@dataclass(frozen=True)
class Row:
    title: str
    when: str  # "9:30 AM", "Now", "All day"; tomorrow's says so: "Tomorrow 9:30 AM"


@dataclass(frozen=True)
class Reading:
    value: str
    word: str


@dataclass(frozen=True)
class Outlook:
    name: str  # "Thu"
    icon: str | None
    high: int
    low: int


@dataclass(frozen=True)
class Now:
    temp: int
    word: str | None
    icon: str | None
    high: int
    low: int
    rain_pct: int | None  # the highest chance in the rest of today, when it is worth a mention
    rain_word: str = "rain"  # or "snow"


@dataclass(frozen=True)
class Chart:
    """Today by local hour (15.5 is 3:30 PM)."""

    temps: tuple[tuple[float, float], ...]
    bars: tuple[tuple[float, int], ...]  # (the hour's start, chance of rain in %)
    now: float
    sunrise: tuple[float, str] | None  # (hour, "6:15 AM")
    sunset: tuple[float, str] | None


@dataclass(frozen=True)
class BriefingContent:
    date: str  # "Wednesday, March 10"
    now: Now | None = None
    air: Reading | None = None  # only when bad
    uv: Reading | None = None  # only when strong
    summary: tuple[str, ...] = ()  # the same line in shorter and shorter words; empty when there is nothing to say
    events: tuple[Row, ...] = ()  # everything that hasn't ended: all-day first, then by start
    days: tuple[Outlook, ...] = ()
    home: tuple[str, ...] = ()
    games: tuple[Row, ...] = ()
    chart: Chart | None = None
    tomorrow: Row | None = None


def briefing_content(card: Card, ha: HaView, now: datetime, tz: tzinfo) -> BriefingContent:
    local = now.astimezone(tz)
    unit = card.briefing.temperature_unit
    forecast = _attribute(ha.entity(WEATHER_FORECAST), "forecast", Forecast)
    aqi = _attribute(ha.entity(WEATHER_AIR), "us_aqi", int)
    briefing = _attribute(ha.entity(BRIEFING_DAY), "day", DayBriefing)
    left = unended(briefing.today or (), now) if briefing is not None else ()
    is_free = briefing is not None and briefing.today is not None and briefing.all_loaded and not left
    today = None if forecast is None else day_of(forecast, now, tz)
    return BriefingContent(
        date=f"{local:%A, %B} {local.day}",
        now=None if today is None else _weather_now(forecast, today, unit, now, tz),
        air=None if aqi is None or aqi <= AIR_SHOWN else Reading(str(aqi), _air_word(aqi)),
        uv=None if today is None or has_set(today, now) else _strong_uv(today),
        summary=summary(forecast, aqi, is_free, unit, now, tz),
        events=_event_rows(left, now, tz),
        days=() if forecast is None else _next_days(forecast, local.date(), unit),
        home=tuple(text for item in card.briefing.items if (text := _home_text(item, ha, now, tz)) is not None),
        games=() if briefing is None else tuple(Row(g.title, clock_time(g.start, tz)) for g in briefing.games
                                                if g.start.timestamp() > now.timestamp()),
        chart=None if today is None else _chart(forecast, today, unit, now, tz),
        tomorrow=None if briefing is None or briefing.tomorrow is None else _tomorrow_row(briefing.tomorrow, tz),
    )


def _attribute[T](entity: EntityData | None, name: str, kind: type[T]) -> T | None:
    value = None if entity is None else entity.attributes.get(name)
    return value if isinstance(value, kind) else None


# ---- the weather --------------------------------------------------------------------------------------------

def _weather_now(forecast: Forecast, today: Day, unit: Unit, now: datetime, tz: tzinfo) -> Now:
    sky = condition(forecast.code, forecast.is_day)
    ahead = (h for h in hours_of_today(forecast, now, tz)
             if h.start.timestamp() + HOUR_S > now.timestamp() and (h.rain_pct or 0) >= RAIN_SHOWN_PCT)
    wettest = max(ahead, key=lambda h: h.rain_pct, default=None)
    return Now(degrees(forecast.temp_c, unit), sky.word, sky.icon, degrees(today.high_c, unit),
               degrees(today.low_c, unit), None if wettest is None else wettest.rain_pct,
               "snow" if wettest is not None and falling_kind(wettest) == SNOW else "rain")


def _air_word(aqi: int) -> str:
    return next((word for limit, word in AIR_WORDS if aqi <= limit), AIR_WORST)


def _strong_uv(today: Day) -> Reading | None:
    uv = 0 if today.uv_max is None else whole(today.uv_max)
    return Reading(str(uv), "Extreme" if uv >= UV_EXTREME else "Very high") if uv >= UV_STRONG else None


def _next_days(forecast: Forecast, today: date, unit: Unit) -> tuple[Outlook, ...]:
    ahead = [d for d in forecast.days if d.date > today][:DAYS_AHEAD]
    return tuple(Outlook(f"{d.date:%a}", condition(d.code).icon, degrees(d.high_c, unit), degrees(d.low_c, unit))
                 for d in ahead)


def _chart(forecast: Forecast, today: Day, unit: Unit, now: datetime, tz: tzinfo) -> Chart | None:
    """None when the charted hours have too few temperatures to draw a line."""
    hours = [(_hour_of(h.start, today.date, tz), h) for h in hours_of_today(forecast, now, tz)]
    temps = tuple((x, in_unit(h.temp_c, unit)) for x, h in hours if h.temp_c is not None)
    if sum(FIRST_HOUR <= x <= LAST_HOUR for x, _ in temps) < MIN_CHART_POINTS:
        return None
    return Chart(temps, tuple((x, h.rain_pct) for x, h in hours if h.rain_pct is not None),
                 _hour_of(now, today.date, tz), *(None if at is None else (_hour_of(at, today.date, tz),
                                                                          clock_time(at, tz))
                                                  for at in (today.sunrise, today.sunset)))


def _hour_of(moment: datetime, day: date, tz: tzinfo) -> float:
    """What the clock reads, in hours from `day`'s midnight. A sunset after midnight is past 24."""
    wall = moment.astimezone(tz).replace(tzinfo=None)
    return (wall - datetime.combine(day, time.min)).total_seconds() / HOUR_S


# ---- the day ------------------------------------------------------------------------------------------------

def _event_rows(events: Iterable[Event], now: datetime, tz: tzinfo) -> tuple[Row, ...]:
    ordered = sorted(events, key=lambda e: (not e.all_day, e.start.timestamp()))
    running = in_progress(ordered, now)
    return tuple(Row(e.summary, ALL_DAY if e.all_day else "Now" if e in running else clock_time(e.start, tz))
                 for e in ordered)


def _tomorrow_row(event: Event, tz: tzinfo) -> Row:
    return Row(event.summary, "All day tomorrow" if event.all_day else f"Tomorrow {clock_time(event.start, tz)}")


def _home_text(item: BriefingItem, ha: HaView, now: datetime, tz: tzinfo) -> str | None:
    """"Trash tonight", or the value alone without a label."""
    entity = ha.entity(item.entity_id)
    today, moment, day = now.astimezone(tz).date(), instant(entity, None), _date(raw_text(entity, None))
    if moment is not None:
        value = _moment_text(moment, today, tz)
    elif day is not None:
        value = _day_name(day, today) or ("today" if item.label else "Today")
    else:
        value = field_value(entity, None, now, tz)
    return None if value is None else f"{item.label} {value}" if item.label else value


def _date(text: str | None) -> date | None:
    """A date with no time, as Home Assistant writes it."""
    if text is None or ISO_DATE.fullmatch(text) is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _moment_text(moment: datetime, today: date, tz: tzinfo) -> str:
    """"6:30 AM" today, "Mon 6:30 AM" within the week ahead, else "Jan 12"."""
    day, clock = moment.astimezone(tz).date(), clock_time(moment, tz)
    if day == today:
        return clock
    name = _day_name(day, today)
    return f"{name} {clock}" if today < day < today + timedelta(days=WEEK) else name


def _day_name(day: date, today: date) -> str:
    """"Mon" within the week ahead, "Jan 12" for any other day, and nothing for today."""
    if day == today:
        return ""
    return f"{day:%a}" if 0 < (day - today).days < WEEK else f"{day:%b} {day.day}"

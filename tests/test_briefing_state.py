"""What the briefing card says, from its three virtual entities and the picked Home Assistant items."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from director.agenda.events import Event
from director.briefing.model import DayBriefing, Game
from director.card.briefing_state import Outlook, Reading, Row, briefing_content
from director.rules import BriefingCard, BriefingItem, Card
from director.weather.forecast import air_data, forecast_data
from tests.card_scenes import FakeHaView, ent
from tests.test_briefing_summary import CLEAR, NOW, NY, RAIN, SNOW, STORM, TODAY, celsius, forecast

FREE = DayBriefing((), True, None, ())


def at(hour: int, minute: int = 0, day: int = 10) -> datetime:
    return datetime(2027, 3, day, hour, minute, tzinfo=NY)


def timed(title: str, start: datetime, minutes: int = 60) -> Event:
    return Event(title, start, start + timedelta(minutes=minutes), False)


def all_day(title: str, day: int = 10) -> Event:
    return Event(title, at(0, day=day), at(0, day=day + 1), True)


def busy(*events: Event, **kw) -> DayBriefing:
    return replace(FREE, today=events, **kw)


def content(report=None, aqi=None, day=None, items=(), entities=None, now=NOW, unit="fahrenheit"):
    virtual = {"briefing.forecast": report and forecast_data(report),
               "briefing.air_quality": None if aqi is None else air_data(aqi),
               "briefing.day": day and ent("0", day=day)}
    card = Card(title="Morning", layout="briefing", briefing=BriefingCard(temperature_unit=unit, items=items))
    ha = FakeHaView(entities={**{k: v for k, v in virtual.items() if v is not None}, **(entities or {})})
    return briefing_content(card, ha, now, NY)


# ---- events -------------------------------------------------------------------------------------------------

def test_events_are_all_day_first_then_by_start_without_the_ended_ones():
    day = busy(timed("Concert", at(18)), timed("Breakfast", at(6), 30), timed("School run", at(7), 30),
               all_day("Holiday"))

    assert content(day=day).events == (Row("Holiday", "All day"), Row("School run", "Now"), Row("Concert", "6:00 PM"))


@pytest.mark.parametrize("event, when", ((timed("Dentist", at(9, 30, day=11)), "Tomorrow 9:30 AM"),
                                         (all_day("Dentist", day=11), "All day tomorrow")))
def test_tomorrows_first_event_says_it_is_tomorrow(event, when):
    assert content(day=replace(FREE, tomorrow=event)).tomorrow == Row("Dentist", when)


def test_a_game_that_has_started_is_gone():
    games = (Game("Harbor at Summit", at(7)), Game("Lakes vs Ridge", at(19, 5)))

    assert content(day=replace(FREE, games=games)).games == (Row("Lakes vs Ridge", "7:05 PM"),)


# ---- the weather --------------------------------------------------------------------------------------------

def test_today_and_the_next_three_days_are_picked_by_date():
    report = forecast(today=TODAY - timedelta(days=1), high_c=celsius(57))
    marked = replace(report, days=tuple(replace(d, low_c=celsius(d.date.day)) for d in report.days))

    said = content(marked)

    assert said.now.low == 10
    assert said.days == (Outlook("Thu", "sun", 57, 11), Outlook("Fri", "sun", 57, 12))


def test_temperatures_follow_the_cards_unit():
    report = replace(forecast(high_c=15.0, low_c=-3.0), temp_c=10.0)

    fahrenheit, metric = content(report).now, content(report, unit="celsius").now

    assert (fahrenheit.temp, fahrenheit.high, fahrenheit.low) == (50, 59, 27)
    assert (metric.temp, metric.high, metric.low) == (10, 15, -3)


@pytest.mark.parametrize("wet, shown", (({15: 29}, None), ({15: 30, 18: 70}, 70), ({3: 90}, None), ({30: 90}, None),
                                        ({7: 40}, 40)),
                         ids=("low", "highest", "past", "tomorrow", "this hour"))
def test_the_rain_chance_is_the_highest_left_today(wet, shown):
    assert content(forecast(wet=wet)).now.rain_pct == shown


@pytest.mark.parametrize("code, word", ((RAIN, "rain"), (SNOW, "snow"), (STORM, "rain")))
def test_the_chance_is_called_snow_when_that_is_what_falls(code, word):
    assert content(forecast(wet={15: 80}, wet_code=code)).now.rain_word == word


def test_a_clear_night_shows_the_moon():
    assert content(replace(forecast(CLEAR), is_day=False)).now.icon == "moon"


@pytest.mark.parametrize("aqi, reading", ((100, None), (101, Reading("101", "Poor")), (151, Reading("151", "Unhealthy")),
                                          (201, Reading("201", "Very unhealthy")), (301, Reading("301", "Hazardous"))))
def test_air_shows_only_when_bad(aqi, reading):
    said = content(forecast(), aqi)

    assert said.air == reading and said.uv is None


@pytest.mark.parametrize("uv, reading", ((7.4, None), (8.0, Reading("8", "Very high")), (11.2, Reading("11", "Extreme"))))
def test_uv_shows_only_when_strong(uv, reading):
    said = content(forecast(uv=uv), 40)

    assert said.uv == reading and said.air is None


def test_uv_is_gone_after_sunset_and_stays_when_sunset_is_unknown():
    report = forecast(uv=9.0, sunset=at(17, 57))

    assert content(report, now=at(17, 56)).uv is not None
    assert content(report, now=at(17, 57)).uv is None
    assert content(forecast(uv=9.0), now=at(20)).uv is not None


def test_the_chart_places_hours_and_the_sun_by_the_local_clock():
    report = forecast(wet={15: 80}, temps={15: 20.0})
    sunny = replace(report, days=tuple(replace(d, sunrise=at(6, 15), sunset=at(17, 57)) for d in report.days))

    chart = content(sunny, unit="celsius").chart

    assert dict(chart.temps)[15.0] == 20.0 and dict(chart.bars)[15.0] == 80
    assert len(chart.temps) == 24
    assert chart.now == pytest.approx(7.2)
    assert (chart.sunrise, chart.sunset) == ((6.25, "6:15 AM"), (pytest.approx(17.95), "5:57 PM"))


def test_a_day_with_too_few_temperatures_has_no_chart():
    report = forecast()
    bare = replace(report, hours=tuple(replace(h, temp_c=None) for h in report.hours))

    assert content(bare).chart is None and content(bare).now is not None


def test_the_clock_change_does_not_move_the_afternoon():
    spring = date(2027, 3, 14)

    chart = content(forecast(today=spring, temps={14: 20.0}), now=datetime(2027, 3, 14, 7, 12, tzinfo=NY),
                    unit="celsius").chart

    assert dict(chart.temps)[14.0] == 20.0


# ---- Home Assistant items -----------------------------------------------------------------------------------

ITEMS = (BriefingItem(entity_id="sensor.trash", label="Trash"), BriefingItem(entity_id="sensor.packages"),
         BriefingItem(entity_id="sensor.laundry", label="Laundry"))


def test_home_items_carry_their_label_unit_and_only_the_time_of_a_moment():
    entities = {"sensor.trash": ent("tonight"), "sensor.packages": ent("2", unit_of_measurement="packages"),
                "sensor.laundry": ent("2027-03-10T14:30:00+00:00", device_class="timestamp")}

    assert content(items=ITEMS, entities=entities).home == ("Trash tonight", "2 packages", "Laundry 9:30 AM")


@pytest.mark.parametrize("moment, text", (
    ("2027-03-10T04:59:00+00:00", "Mar 9"), ("2027-03-10T05:00:00+00:00", "12:00 AM"),
    ("2027-03-11T04:59:00+00:00", "11:59 PM"), ("2027-03-11T05:00:00+00:00", "Thu 12:00 AM"),
    ("2027-03-15T10:30:00+00:00", "Mon 6:30 AM"), ("2027-03-17T03:59:00+00:00", "Tue 11:59 PM"),
    ("2027-03-17T04:00:00+00:00", "Mar 17"), ("2028-01-12T15:00:00+00:00", "Jan 12")),
    ids=("last night", "midnight", "tonight", "tomorrow", "after the clock change", "last minute of six days",
         "a week", "next year"))
@pytest.mark.parametrize("now", (at(0), NOW, at(23, 59)), ids=("midnight", "morning", "last minute"))
def test_a_moment_says_its_day_unless_it_is_today(moment, text, now):
    entities = {"sensor.trash": ent(moment, device_class="timestamp")}

    assert content(items=ITEMS[:1], entities=entities, now=now).home == (f"Trash {text}",)


@pytest.mark.parametrize("state, text", (("2027-03-10", "today"), ("2027-03-11", "Thu"), ("2027-03-16", "Tue"),
                                         ("2027-03-17", "Mar 17"), ("2027-03-09", "Mar 9"),
                                         ("2027-13-45", "2027-13-45"), ("20270311", "20270311")))
def test_a_date_is_said_the_same_way_without_a_time(state, text):
    assert content(items=ITEMS[:1], entities={"sensor.trash": ent(state)}).home == (f"Trash {text}",)


def test_a_date_alone_starts_with_a_capital():
    assert content(items=ITEMS[1:2], entities={"sensor.packages": ent("2027-03-10")}).home == ("Today",)


def test_unavailable_unknown_and_missing_items_are_left_out():
    entities = {"sensor.trash": ent("unavailable"), "sensor.packages": ent("unknown")}

    assert content(items=ITEMS, entities=entities).home == ()


# ---- missing sources ----------------------------------------------------------------------------------------

def test_the_date_stands_alone_when_nothing_has_loaded():
    said = content()

    assert said.date == "Wednesday, March 10"
    assert (said.now, said.chart, said.summary, said.events, said.days, said.tomorrow) == (None, None, (), (), (), None)


FULL = {"report": forecast(RAIN, uv=9.0), "aqi": 160, "day": busy(timed("Haircut", at(12)),
                                                                  games=(Game("Lakes vs Ridge", at(19)),))}


@pytest.mark.parametrize("missing, emptied", (("report", {"now", "uv", "days", "chart"}), ("aqi", {"air", "summary"}),
                                              ("day", {"events", "games"})))
def test_a_missing_source_removes_only_its_own_part(missing, emptied):
    whole, partial = content(**FULL), content(**{**FULL, missing: None})

    changed = {name for name in vars(whole) if getattr(whole, name) != getattr(partial, name)}
    assert changed == emptied


@pytest.mark.parametrize("day, free", ((FREE, True), (replace(FREE, all_loaded=False), False),
                                       (replace(FREE, today=None, all_loaded=False), False), (None, False),
                                       (busy(timed("Haircut", at(12))), False),
                                       (busy(timed("Breakfast", at(6), 30)), True)),
                         ids=("free", "one calendar down", "none loaded", "no day", "busy", "all ended"))
def test_nothing_planned_needs_every_calendar_and_no_events(day, free):
    assert ("nothing planned" in content(forecast(), day=day).summary[0]) is free


def test_equal_inputs_make_equal_content():
    assert content(**FULL) == content(**FULL)

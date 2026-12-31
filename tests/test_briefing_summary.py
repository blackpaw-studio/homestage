"""The briefing card's one-line summary: one rule per test, then which wins when several match."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from director.card.briefing_summary import degrees, summary
from director.weather.forecast import Day, Forecast, Hour

NY = ZoneInfo("America/New_York")
TODAY = date(2027, 3, 10)
NOW = datetime(2027, 3, 10, 7, 12, tzinfo=NY)
CLEAR, CLOUDY, FOG, RAIN, SNOW, STORM = 0, 3, 45, 63, 73, 95


def celsius(fahrenheit: float) -> float:
    return (fahrenheit - 32) * 5 / 9


def forecast(code=CLEAR, high_c=15.0, low_c=6.0, uv=3.0, wet=None, wet_code=RAIN, temps=None, today=TODAY,
             tz=NY) -> Forecast:
    """Two days of hours from `today`'s midnight; `wet` maps an hour (24 and up: tomorrow) to its chance of rain."""
    wet, temps = wet or {}, temps or {}
    midnight = datetime(today.year, today.month, today.day, tzinfo=tz)

    def hour(h: int) -> Hour:
        chance = wet.get(h, 0)
        return Hour(midnight + timedelta(hours=h), temps.get(h, 10.0), chance, wet_code if chance else CLOUDY)

    days = tuple(Day(today + timedelta(days=i), CLEAR, high_c, low_c, uv, None, None) for i in range(4))
    return Forecast(10.0, code, True, tuple(hour(h) for h in range(48)), days)


def said(report: Forecast | None = None, aqi: int | None = 40, free: bool = False, unit: str = "fahrenheit",
         now: datetime = NOW) -> str | None:
    """The fullest wording."""
    return next(iter(summary(report, aqi, free, unit, now, NY)), None)


# ---- one rule at a time -------------------------------------------------------------------------------------

@pytest.mark.parametrize("aqi, warned", ((150, False), (151, True), (320, True), (None, False)))
def test_unhealthy_air(aqi, warned):
    assert (said(forecast(), aqi) == "Unhealthy air, limit time outside") is warned


@pytest.mark.parametrize("chance, text", ((49, "Clear and mild"), (50, "Rain from 3 PM, bring an umbrella")))
def test_rain_later_today_from_an_even_chance(chance, text):
    assert said(forecast(wet={15: chance, 16: 90 if chance >= 50 else 0})) == text


@pytest.mark.parametrize("code, text", ((RAIN, "Rain from 3 PM, bring an umbrella"), (SNOW, "Snow from 3 PM"),
                                        (STORM, "Storms from 3 PM, bring an umbrella")))
def test_what_falls_is_named_and_only_rain_and_storms_need_an_umbrella(code, text):
    assert said(forecast(wet={15: 80}, wet_code=code)) == text


@pytest.mark.parametrize("temp, word", ((8.0, "Rain"), (-3.0, "Snow")))
def test_a_likely_hour_whose_code_is_dry_goes_by_its_temperature(temp, word):
    assert said(forecast(wet={15: 80}, wet_code=CLOUDY, temps={15: temp})).startswith(f"{word} from 3 PM")


@pytest.mark.parametrize("wet", ({5: 90, 6: 90}, {24: 90, 30: 90}), ids=("already past", "only tomorrow"))
def test_rain_at_another_time_is_not_mentioned(wet):
    assert said(forecast(wet=wet)) == "Clear and mild"


def test_rain_that_is_falling_says_when_it_stops():
    wet = {h: 80 for h in range(6, 11)}

    assert said(forecast(RAIN, wet=wet)) == "Rain until 11 AM"
    assert said(forecast(SNOW, wet=wet)) == "Snow until 11 AM"


def test_rain_with_no_dry_hour_left_today():
    assert said(forecast(RAIN, wet={h: 80 for h in range(48)})) == "Rain for the rest of the day"


@pytest.mark.parametrize("unit, high_c, text", (
    ("fahrenheit", celsius(89.4), "Clear and warm"), ("fahrenheit", celsius(89.6), "Hot today, high of 90°"),
    ("celsius", 31.4, "Clear and warm"), ("celsius", 31.6, "Hot today, high of 32°")))
def test_a_hot_day_by_the_number_shown(unit, high_c, text):
    assert said(forecast(high_c=high_c), unit=unit) == text


@pytest.mark.parametrize("unit, low_c, text", (
    ("fahrenheit", celsius(20.6), "Clear and cold"), ("fahrenheit", celsius(20.4), "Very cold, low of 20°"),
    ("celsius", -6.4, "Clear and cold"), ("celsius", -6.6, "Very cold, low of -7°")))
def test_a_very_cold_day_by_the_number_shown(unit, low_c, text):
    assert said(forecast(high_c=1.0, low_c=low_c), unit=unit) == text


@pytest.mark.parametrize("uv, text", ((7.4, "Clear and mild"), (8.0, "Strong sun, wear sunscreen"),
                                      (None, "Clear and mild")))
def test_strong_sun(uv, text):
    assert said(forecast(uv=uv)) == text


@pytest.mark.parametrize("high_c, feel", ((4.9, "cold"), (5.0, "cool"), (12.9, "cool"), (13.0, "mild"),
                                          (23.9, "mild"), (24.0, "warm")))
def test_the_feel_follows_todays_high(high_c, feel):
    assert said(forecast(high_c=high_c)) == f"Clear and {feel}"


@pytest.mark.parametrize("code, text", ((FOG, "Foggy and mild"), (None, "Mild")))
def test_conditions_that_do_not_read_as_they_are(code, text):
    assert said(forecast(code)) == text


# ---- a free day ---------------------------------------------------------------------------------------------

def test_a_free_day_is_added_to_ordinary_weather_only():
    assert said(forecast(), free=True) == "Clear and mild, nothing planned"
    assert said(forecast(wet={15: 80}), free=True) == "Rain from 3 PM, bring an umbrella"


def test_without_a_forecast_only_the_air_and_a_free_day_are_left():
    assert said(None) is None
    assert said(None, free=True) == "Nothing planned"
    assert said(None, 160, free=True) == "Unhealthy air, limit time outside"


# ---- priority -----------------------------------------------------------------------------------------------

def test_the_first_matching_rule_wins():
    everything = {"high_c": 36.0, "uv": 9.0, "wet": {15: 80}}

    assert said(forecast(**everything), 160) == "Unhealthy air, limit time outside"
    assert said(forecast(**everything)) == "Rain from 3 PM, bring an umbrella"
    assert said(forecast(**{**everything, "wet": {}})) == "Hot today, high of 97°"
    assert said(forecast(**{**everything, "wet": {}, "high_c": 25.0})) == "Strong sun, wear sunscreen"


# ---- shorter wordings, for a line that is too long -----------------------------------------------------------

def test_a_shorter_wording_keeps_the_news():
    assert summary(forecast(wet={15: 80}), 40, False, "celsius", NOW, NY)[-1] == "Rain from 3 PM"
    assert summary(forecast(2), 40, True, "celsius", NOW, NY)[-1] == "Partly cloudy, nothing planned"


def test_a_forecast_from_before_midnight_still_reads_the_right_day():
    report = forecast(wet={24 + 15: 80}, today=TODAY - timedelta(days=1))

    assert said(report) == "Rain from 3 PM, bring an umbrella"


@pytest.mark.parametrize("temp_c, unit, shown", ((-0.4, "celsius", 0), (0.5, "celsius", 1), (-17.8, "fahrenheit", 0),
                                                 (38.3, "fahrenheit", 101)))
def test_degrees_are_whole_numbers_in_the_chosen_unit(temp_c, unit, shown):
    assert degrees(temp_c, unit) == shown

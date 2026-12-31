"""The forecast and air quality pollers: polling only while wanted, the midnight refresh, staleness, retries and a
location change. Fake clock and fetches: no network, no sleeping."""

import asyncio
import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from director.activities.model import WEATHER_AIR, WEATHER_FORECAST
from director.config import LocationConfig
from director.weather.fetch import WeatherFetchFailed, WeatherReply
from director.weather.forecast import Forecast
from director.weather.report import STALE_S, air_report, forecast_report
from tests.fakes import FakeClock, settle

ZONE = ZoneInfo("America/Chicago")
HOME = LocationConfig(lat=40.0, lon=-100.0, tz="America/Chicago")
MOVED = LocationConfig(lat=41.0, lon=-101.0, tz="America/Chicago")
START = datetime(2027, 3, 1, 18, 0, tzinfo=timezone.utc)  # noon at home
FIXTURES = Path(__file__).parent / "fixtures" / "weather"
FORECAST = WeatherReply(200, (FIXTURES / "forecast.json").read_bytes())
AIR = WeatherReply(200, (FIXTURES / "air_quality.json").read_bytes())
DOWN = WeatherFetchFailed("timeout")


class FakeSun:
    def sunrise(self, day: date):
        return datetime(day.year, day.month, day.day, 6, 30, tzinfo=ZONE)

    def sunset(self, day: date):
        return None


class Script:
    """Replies in order (a reply, or an exception to raise); the last repeats. `gate` holds a call until set."""

    def __init__(self, clock: FakeClock, *replies) -> None:
        self.clock = clock
        self.replies = list(replies)
        self.calls: list[datetime] = []
        self.places: list[tuple[float, float]] = []
        self.gate: asyncio.Event | None = None

    async def __call__(self, lat: float, lon: float) -> WeatherReply:
        self.calls.append(self.clock.now())
        self.places.append((lat, lon))
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if self.gate is not None:
            await self.gate.wait()
        if isinstance(reply, Exception):
            raise reply
        return reply


class Rig:
    def __init__(self, *replies, start=START, wanted=True, kind="forecast", clock=None) -> None:
        self.clock = clock or FakeClock(start)
        self.location, self.wanted = HOME, wanted
        self.fetch = Script(self.clock, *replies)
        args = (self.fetch, self.clock, lambda: self.location, lambda: self.wanted)
        self.report = forecast_report(*args, FakeSun()) if kind == "forecast" else air_report(*args)
        self.id = WEATHER_FORECAST if kind == "forecast" else WEATHER_AIR
        self.heard: list = []
        self.report.add_listener(lambda: self.heard.append(self.entity()))
        self.task: asyncio.Task | None = None

    def entity(self):
        return self.report.entity(self.id)

    async def start(self) -> "Rig":
        self.task = asyncio.create_task(self.report.run())
        await settle()
        return self

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


@pytest.fixture
async def rig_for():
    rigs: list[Rig] = []

    async def make(*replies, **kw) -> Rig:
        rig = Rig(*replies, **kw)
        rigs.append(rig)
        return await rig.start()

    yield make
    for rig in rigs:
        await rig.stop()


async def test_the_forecast_entity_holds_the_parsed_reply_with_the_suns_times(rig_for):
    rig = await rig_for(FORECAST)

    entity = rig.entity()

    forecast = entity.attributes["forecast"]
    assert entity.state == "cloud" and isinstance(forecast, Forecast)
    assert forecast.days[0].sunrise == datetime(2027, 3, 1, 6, 30, tzinfo=ZONE) and forecast.days[0].sunset is None
    assert rig.fetch.places == [(HOME.lat, HOME.lon)]
    assert rig.report.entity(WEATHER_AIR) is None


async def test_the_air_entity_holds_the_index(rig_for):
    rig = await rig_for(AIR, kind="air")

    assert rig.entity().state == "62" and rig.entity().attributes["us_aqi"] == 62


async def test_nothing_is_fetched_until_wanted_and_waking_again_does_not_fetch_early(rig_for):
    rig = await rig_for(FORECAST, wanted=False)
    await rig.clock.advance(3600)
    assert rig.fetch.calls == [] and rig.entity() is None

    rig.wanted = True
    rig.report.wake()
    await settle()
    rig.report.wake()
    await settle()

    assert len(rig.fetch.calls) == 1


@pytest.mark.parametrize(("kind", "reply", "interval"), [("forecast", FORECAST, 900), ("air", AIR, 3600)])
async def test_each_report_is_fetched_on_its_own_interval(rig_for, kind, reply, interval):
    rig = await rig_for(reply, kind=kind)

    await rig.clock.advance(interval - 1)
    assert len(rig.fetch.calls) == 1
    await rig.clock.advance(1)

    assert len(rig.fetch.calls) == 2


async def test_the_entity_is_the_same_object_until_a_new_report_arrives(rig_for):
    rig = await rig_for(FORECAST)
    first = rig.entity()
    await rig.clock.advance(600)
    assert rig.entity() is first

    await rig.clock.advance(300)

    assert rig.entity() is not first and len(rig.heard) == 2


# An ordinary day, the 23 hour spring-forward day and the 25 hour fall-back day.
@pytest.mark.parametrize("today", [date(2027, 3, 1), date(2027, 3, 14), date(2027, 11, 7)])
async def test_the_forecast_is_fetched_just_after_local_midnight_on_any_length_of_day(rig_for, today):
    start = datetime.combine(today, datetime.min.time(), ZONE) + timedelta(minutes=31)
    midnight = datetime.combine(today + timedelta(days=1), datetime.min.time(), ZONE)
    rig = await rig_for(FORECAST, start=start.astimezone(timezone.utc))

    await rig.clock.advance_to(midnight + timedelta(seconds=4))
    before = len(rig.fetch.calls)
    await rig.clock.advance(1)

    assert len(rig.fetch.calls) == before + 1
    assert rig.fetch.calls[-1].timestamp() == midnight.timestamp() + 5


async def test_a_failure_just_after_midnight_backs_off_instead_of_spinning(rig_for):
    midnight = datetime(2027, 3, 2, tzinfo=ZONE)
    rig = await rig_for(FORECAST, DOWN, start=(midnight - timedelta(minutes=5)).astimezone(timezone.utc))

    await rig.clock.advance_to(midnight + timedelta(seconds=64))
    assert len(rig.fetch.calls) == 2
    await rig.clock.advance(1)

    assert len(rig.fetch.calls) == 3


async def test_the_air_report_ignores_midnight(rig_for):
    midnight = datetime(2027, 3, 2, tzinfo=ZONE)
    rig = await rig_for(AIR, kind="air", start=(midnight - timedelta(minutes=5)).astimezone(timezone.utc))

    await rig.clock.advance_to(midnight + timedelta(minutes=5))

    assert len(rig.fetch.calls) == 1


async def test_a_failure_retries_after_a_minute_and_doubles_up_to_the_interval(rig_for):
    rig = await rig_for(DOWN)

    for delay in (60, 120, 240, 480, 900, 900):
        before = len(rig.fetch.calls)
        await rig.clock.advance(delay - 1)
        assert len(rig.fetch.calls) == before
        await rig.clock.advance(1)
        assert len(rig.fetch.calls) == before + 1


@pytest.mark.parametrize("wanted_later", [True, False])
async def test_the_last_report_is_kept_for_three_hours_then_dropped_and_listeners_told(rig_for, wanted_later):
    rig = await rig_for(FORECAST, DOWN)
    rig.wanted = wanted_later

    await rig.clock.advance(STALE_S - 60)
    assert STALE_S == 3 * 3600 and rig.entity() is not None and len(rig.heard) == 1
    await rig.clock.advance(60)

    assert rig.entity() is None and rig.heard[-1] is None and len(rig.heard) == 2


async def test_a_streak_of_failures_logs_once_and_its_end_logs_once(rig_for, caplog):
    with caplog.at_level(logging.INFO):
        rig = await rig_for(DOWN, DOWN, WeatherReply(500, b""), FORECAST)
        await rig.clock.advance(60 + 120 + 240)

    assert rig.entity() is not None
    assert [r.levelno for r in caplog.records] == [logging.WARNING, logging.INFO]


async def test_a_location_change_clears_the_data_and_asks_for_the_new_place(rig_for):
    rig = await rig_for(FORECAST)
    rig.location = MOVED
    rig.fetch.gate = asyncio.Event()

    rig.report.location_changed()
    await settle()

    assert rig.entity() is None and rig.heard[-1] is None
    assert rig.fetch.places[-1] == (MOVED.lat, MOVED.lon)


async def test_a_reply_in_flight_across_a_location_change_is_discarded(rig_for):
    clock = FakeClock(START)
    rig = Rig(FORECAST, clock=clock)
    rig.fetch.gate = asyncio.Event()
    await rig.start()
    try:
        rig.location = MOVED
        rig.report.location_changed()
        old, rig.fetch.gate = rig.fetch.gate, asyncio.Event()  # the next call is held on its own gate
        old.set()
        await settle()

        assert rig.entity() is None and rig.heard == []
        assert rig.fetch.places == [(HOME.lat, HOME.lon), (MOVED.lat, MOVED.lon)]
    finally:
        await rig.stop()


async def test_failing_air_leaves_the_forecast_alone(rig_for):
    clock = FakeClock(START)
    forecast = await rig_for(FORECAST, clock=clock)
    air = await rig_for(DOWN, kind="air", clock=clock)

    await clock.advance(900)

    assert forecast.entity() is not None and air.entity() is None
    assert len(forecast.fetch.calls) == 2

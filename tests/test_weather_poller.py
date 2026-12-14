"""The rain nowcast poller: cadence by provider, polling only while wanted, staleness, a location change, and the
Pirate Weather fallback. Fake clock and fetches: no network, no sleeping."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from director.activities.model import WEATHER_RAIN
from director.config import LocationConfig
from director.weather.config import WeatherSettings
from director.weather.fetch import WeatherFetchFailed, WeatherReply
from director.weather.poller import OM_POLL_S, PW_POLL_S, RainNowcast
from tests.fakes import FakeClock, settle

START = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)
HOME = LocationConfig(lat=41.0, lon=-122.4, tz="America/Los_Angeles")
MOVED = LocationConfig(lat=41.2, lon=-122.6, tz="America/Denver")
KEY = "k3y0123456789abcd"  # not a real key
STEP = timedelta(minutes=15)


def om_body(now: datetime, mm: list[float] | None = None) -> bytes:
    """An Open-Meteo reply: one past step and eight ahead, labelled by interval end, `mm` per 15 minutes."""
    first = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0) - STEP
    totals = mm if mm is not None else [0.0] * 9
    labels = [int((first + STEP * (i + 1)).timestamp()) for i in range(9)]
    return json.dumps({"minutely_15": {"time": labels, "precipitation": totals}}).encode()


def pw_body(now: datetime, mm: float = 0.0) -> bytes:
    first = now.replace(second=0, microsecond=0)
    data = [{"time": int((first + timedelta(minutes=i)).timestamp()), "precipIntensity": mm} for i in range(61)]
    return json.dumps({"minutely": {"data": data}}).encode()


class Script:
    """A fake fetch: replies in order (a reply, or an exception to raise); the last one repeats."""

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.calls: list[tuple] = []

    async def __call__(self, *args) -> WeatherReply:
        self.calls.append(args)
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


def ok(body: bytes) -> WeatherReply:
    return WeatherReply(200, body)


class Rig:
    def __init__(self, om, pw=None, weather=WeatherSettings(), wanted=True) -> None:
        self.clock = FakeClock(START)
        self.location, self.weather, self.wanted = HOME, weather, wanted
        self.pw = pw or Script(ok(b"{}"))
        self.rain = RainNowcast(om, self.pw, self.clock, lambda: self.location, lambda: self.weather,
                                lambda: self.wanted)
        self.heard = 0
        self.rain.add_listener(self._hear)
        self.task: asyncio.Task | None = None

    def _hear(self) -> None:
        self.heard += 1

    async def start(self) -> "Rig":
        self.task = asyncio.create_task(self.rain.run())
        await settle()
        return self

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def entity(self):
        return self.rain.entity(WEATHER_RAIN)


@pytest.fixture
async def rig_for():
    rigs: list[Rig] = []

    async def make(om, **kw) -> Rig:
        rig = Rig(om, **kw)
        rigs.append(rig)
        return await rig.start()

    yield make
    for rig in rigs:
        await rig.stop()


PIRATE = WeatherSettings(provider="auto", pirate_weather_key=KEY)


async def test_nothing_is_fetched_while_no_activity_wants_the_rain_until_one_does(rig_for):
    om = Script(ok(om_body(START)))
    rig = await rig_for(om, wanted=False)
    await rig.clock.advance(3600)
    assert om.calls == [] and rig.entity() is None
    rig.wanted = True
    rig.rain.wake()
    await settle()
    assert om.calls == [(HOME.lat, HOME.lon)]


async def test_open_meteo_is_polled_every_ten_minutes(rig_for):
    om = Script(ok(om_body(START)))
    rig = await rig_for(om)
    assert len(om.calls) == 1
    await rig.clock.advance(OM_POLL_S)
    assert len(om.calls) == 2
    await rig.clock.advance(OM_POLL_S * 2)
    assert len(om.calls) == 4 and OM_POLL_S == 600


async def test_pirate_weather_is_polled_every_five_minutes_and_open_meteo_is_left_alone(rig_for):
    om, pw = Script(ok(om_body(START))), Script(ok(pw_body(START)))
    rig = await rig_for(om, pw=pw, weather=PIRATE)
    await rig.clock.advance(PW_POLL_S * 2)
    assert len(pw.calls) == 3 and om.calls == [] and PW_POLL_S == 300
    assert pw.calls[0] == (KEY, HOME.lat, HOME.lon)


async def test_the_open_meteo_provider_ignores_a_stored_key(rig_for):
    om, pw = Script(ok(om_body(START))), Script(ok(pw_body(START)))
    await rig_for(om, pw=pw, weather=WeatherSettings(provider="open-meteo", pirate_weather_key=KEY))
    assert len(om.calls) == 1 and pw.calls == []


async def test_an_open_meteo_reply_becomes_a_coarse_entity_in_the_homes_zone(rig_for):
    rig = await rig_for(Script(ok(om_body(START, [0.0, 0.0, 0.1, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0]))))
    got = rig.entity()
    assert got.attributes["resolution_min"] == 15 and got.attributes["source"] == "open-meteo"
    forecast = got.attributes["forecast"]
    assert forecast[0] == {"datetime": "2026-12-14T10:00:00-08:00", "precipitation": 0.0}  # the bucket 18:00 UTC starts
    assert [f["precipitation"] for f in forecast[:4]] == [0.0, 0.4, 2.0, 0.0]  # mm per 15 min x4
    assert float(got.state) == 2.0
    assert rig.heard == 1


async def test_the_state_is_the_peak_over_the_next_hour_only(rig_for):
    rig = await rig_for(Script(ok(om_body(START, [0, 0, 0, 0, 0, 0, 0, 0, 5.0]))))
    assert float(rig.entity().state) == 0.0


async def test_buckets_that_have_ended_drop_off_the_entity_as_time_passes(rig_for):
    rig = await rig_for(Script(ok(om_body(START)), WeatherFetchFailed("timeout")))
    assert len(rig.entity().attributes["forecast"]) == 8  # the 17:45 bucket ended at 18:00
    await rig.clock.advance(20 * 60)
    assert rig.entity().attributes["forecast"][0]["datetime"] == "2026-12-14T10:15:00-08:00"


async def test_a_pirate_reply_is_minutely_with_its_source_and_resolution(rig_for):
    rig = await rig_for(Script(), pw=Script(ok(pw_body(START, 2.5))), weather=PIRATE)
    got = rig.entity()
    assert got.attributes["resolution_min"] == 1 and got.attributes["source"] == "pirate-weather"
    assert len(got.attributes["forecast"]) == 61 and float(got.state) == 2.5


async def test_a_rejected_pirate_key_falls_back_to_open_meteo_in_the_same_poll_and_logs_once(rig_for, caplog):
    om = Script(ok(om_body(START)))
    pw = Script(WeatherReply(401, b'{"error":"bad key"}'))
    with caplog.at_level(logging.INFO):
        rig = await rig_for(om, pw=pw, weather=PIRATE)
        assert len(om.calls) == 1 and rig.entity().attributes["source"] == "open-meteo"
        await rig.clock.advance(PW_POLL_S * 3)
    assert len(pw.calls) == 4 and len(om.calls) == 4  # Pirate is retried on its cadence
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


async def test_a_malformed_reply_is_logged_and_polling_continues_on_the_next_cycle(rig_for, caplog):
    bad = ok(b'{"minutely_15": {"time": [99999999999999999999], "precipitation": [1.0]}}')
    om = Script(bad, ok(om_body(START)))
    with caplog.at_level(logging.INFO):
        rig = await rig_for(om)
        assert rig.entity() is None
        await rig.clock.advance(OM_POLL_S)
    assert len(om.calls) == 2 and rig.entity() is not None
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


@pytest.mark.parametrize("body", [b'{"minutely": {"data": []}}', b"{}", None])
async def test_an_unusable_pirate_reply_falls_back_to_open_meteo_in_the_same_poll(rig_for, caplog, body):
    if body is None:  # parses, but covers well under an hour
        data = json.loads(pw_body(START))["minutely"]["data"][:10]
        body = json.dumps({"minutely": {"data": data}}).encode()
    om = Script(ok(om_body(START)))
    with caplog.at_level(logging.INFO):
        rig = await rig_for(om, pw=Script(ok(body)), weather=PIRATE)
    assert len(om.calls) == 1 and rig.entity().attributes["source"] == "open-meteo"
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


async def test_pirate_recovery_is_logged_and_the_source_switches_back(rig_for, caplog):
    pw = Script(WeatherReply(401, b""), ok(pw_body(START)))
    with caplog.at_level(logging.INFO):
        rig = await rig_for(Script(ok(om_body(START))), pw=pw, weather=PIRATE)
        await rig.clock.advance(PW_POLL_S)
    assert rig.entity().attributes["source"] == "pirate-weather"
    assert any(r.levelno == logging.INFO and "recovered" in r.message for r in caplog.records)


async def test_both_providers_failing_keeps_the_old_snapshot_and_logs_once(rig_for, caplog):
    om = Script(ok(om_body(START)), WeatherFetchFailed("timeout"))
    with caplog.at_level(logging.INFO):
        rig = await rig_for(om)
        await rig.clock.advance(OM_POLL_S * 3)
    assert rig.entity() is not None
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


async def test_data_goes_stale_when_too_little_of_the_hour_is_left_then_the_entity_goes_away(rig_for):
    rig = await rig_for(Script(ok(om_body(START)), WeatherFetchFailed("timeout")))
    await rig.clock.advance(74 * 60)  # 19:14: the 19:00 bucket is still first, and four buckets cover the hour
    assert rig.entity() is not None
    await rig.clock.advance(2 * 60)  # 19:16: only three buckets are left
    assert rig.entity() is None


async def test_a_reply_with_no_usable_steps_is_a_failure_not_an_empty_entity(rig_for):
    rig = await rig_for(Script(ok(om_body(START, [None] * 9))))
    assert rig.entity() is None


async def test_a_location_change_drops_the_snapshot_at_once_and_fetches_the_new_point(rig_for):
    om = Script(ok(om_body(START)))
    rig = await rig_for(om)
    heard = rig.heard
    rig.location = MOVED
    rig.rain.location_changed()
    assert rig.entity() is None and rig.heard == heard + 1
    await settle()
    assert om.calls[-1] == (MOVED.lat, MOVED.lon) and rig.entity() is not None
    assert rig.entity().attributes["forecast"][0]["datetime"].endswith("-07:00")  # Denver


async def test_a_poll_in_flight_across_a_location_change_is_discarded(rig_for):
    gate = asyncio.Event()
    calls = []

    async def om(lat, lon):
        calls.append((lat, lon))
        if len(calls) == 1:
            await gate.wait()
            return ok(om_body(START, [9.0] * 9))  # the old place's rain
        return ok(om_body(START))

    rig = await rig_for(om)
    rig.location = MOVED
    rig.rain.location_changed()
    await settle()
    gate.set()
    await settle()
    assert calls == [(HOME.lat, HOME.lon), (MOVED.lat, MOVED.lon)]
    assert float(rig.entity().state) == 0.0


async def test_a_settings_change_polls_again_now(rig_for):
    om, pw = Script(ok(om_body(START))), Script(ok(pw_body(START)))
    rig = await rig_for(om, pw=pw)
    rig.weather = PIRATE
    rig.rain.settings_changed()
    await settle()
    assert len(pw.calls) == 1 and rig.entity().attributes["source"] == "pirate-weather"


async def test_only_weather_rain_is_served(rig_for):
    rig = await rig_for(Script(ok(om_body(START))))
    assert rig.rain.entity("weather.home") is None and rig.rain.entity("nws.alerts") is None


@pytest.mark.parametrize("failure", [
    WeatherFetchFailed("ClientConnectorError"), WeatherFetchFailed("too large"), WeatherReply(401, b"nope"),
    WeatherReply(403, b""), WeatherReply(200, b"not json"), WeatherReply(200, b'{"minutely": 3}'),
])
async def test_no_log_line_holds_the_key_or_the_keyed_path(rig_for, caplog, failure):
    with caplog.at_level(logging.DEBUG):
        rig = await rig_for(Script(ok(om_body(START))), pw=Script(failure), weather=PIRATE)
        await rig.clock.advance(PW_POLL_S * 2)
    assert caplog.records and KEY not in caplog.text and "/forecast/" not in caplog.text
    assert KEY not in repr(rig.entity()) and KEY not in repr(rig.rain.__dict__.get("_snapshot"))

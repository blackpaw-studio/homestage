"""The briefing card's tomorrow, as the director wires it: nothing it does may reach today, and it has to be running.
Built by `build_services` with fakes throughout: no network, processes or sleeping."""

from __future__ import annotations

import asyncio
import signal
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import director.__main__ as main
from director.card.render_pool import inline_pool
from director.ha import EntityData, HaUnavailable, NullHa
from director.render_monitor import RenderMonitor
from tests.fakes import FakeClock, settle
from tests.test_agenda_tomorrow import native_calendars
from tests.test_api_calendars import LINK_PATCH
from tests.test_main import (
    BRIEFING_SOURCE, KNICKS_ACTIVITY, OWN_HOST, FakeSites, _boot, _cfg, _NwsScript, _OpenMeteoScript, _put_settings,
    _SportsScript,
)

HOME = ZoneInfo("America/Los_Angeles")  # the config's zone
START = datetime(2026, 12, 21, 7, 0, tzinfo=ZoneInfo("America/New_York"))  # as tests.test_agenda_tomorrow
CALENDAR = "calendar.family"


class Calendars:
    """HA's get_events: empty days. `failing` makes every day but today's fail."""

    def __init__(self, failing: bool = False) -> None:
        self.failing = failing
        self.days: list[int] = []

    async def __call__(self, asked, start, end):
        self.days.append(start.day)
        if self.failing and start.date() != START.astimezone(HOME).date():
            raise HaUnavailable("down")
        return {calendar: {"events": []} for calendar in asked}


@pytest.fixture
async def built(aiohttp_client, tmp_path, monkeypatch):
    """A director with a briefing card saved; `run` starts pollers one at a time, in the order given."""
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    tasks: list[asyncio.Task] = []
    made: list = []

    async def build(fetch: Calendars, **saved):
        clock = FakeClock(START)
        services = main.build_services(_cfg(tmp_path), _boot(_cfg(tmp_path)), clock, None, "1", environ={},
                                       agenda_fetch=fetch, forecast_reply=_OpenMeteoScript("forecast"),
                                       air_reply=_OpenMeteoScript("air_quality"))
        made.append(services)
        client = await aiohttp_client(services.api_app, headers=OWN_HOST)
        sources = (await (await client.get("/api/settings")).json())["settings"]["sources"]
        assert (await _put_settings(client, sources=[*sources, BRIEFING_SOURCE], **saved)).status == 200

        async def run(*pollers) -> None:
            for poller in pollers:
                tasks.append(asyncio.create_task(poller.run()))
                await settle()

        return services, clock, run

    yield build
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    for services in made:
        await services.close()


async def test_a_link_stuck_expanding_tomorrow_does_not_hold_up_today(built, monkeypatch):
    monkeypatch.setattr(main, "native_calendars",
                        lambda clock, http: native_calendars(clock, tomorrow_hangs=True))
    services, _, run = await built(Calendars(), calendar_sources=[LINK_PATCH])

    await run(services.tomorrow, services.agenda)  # tomorrow first: it is already stuck when today asks

    assert [e.summary for e in services.agenda.day_events().events] == ["Swim"]
    assert services.tomorrow.day_events().loaded == 0


async def test_a_failing_tomorrow_is_not_reported_as_a_calendar_error(built, monkeypatch):
    monkeypatch.setattr(NullHa, "connected", True)  # else HA's own calendars are left out of the report anyway
    monkeypatch.setattr(NullHa, "entity", lambda _self, _id: EntityData("off", {}))
    services, _, run = await built(Calendars(failing=True), calendars=[CALENDAR])

    await run(services.agenda, services.tomorrow)

    assert services.tomorrow.errors()  # it did fail
    assert services.runner.status()["calendar_errors"] == {}


async def test_a_calendar_change_in_ha_refetches_tomorrow(built, monkeypatch):
    state, listeners = ["off"], []
    monkeypatch.setattr(NullHa, "entity", lambda _self, _id: EntityData(state[0], {}))
    monkeypatch.setattr(NullHa, "add_listener", lambda _self, listener: listeners.append(listener))
    calendars = Calendars()
    services, _, run = await built(calendars, calendars=[CALENDAR])
    await run(services.tomorrow)
    assert calendars.days == [22]

    state[0] = "on"
    for listener in listeners:
        listener()
    await settle()

    assert calendars.days == [22, 22]


async def test_the_running_director_reads_both_days_for_a_saved_briefing_card(built, tmp_path, monkeypatch):
    monkeypatch.setattr(NullHa, "entity", lambda _self, _id: EntityData("off", {}))
    await built(Calendars(), calendars=[CALENDAR], activities=[KNICKS_ACTIVITY])  # saves the settings the served director starts from
    calendars, real_build, served = Calendars(), main.build_services, []
    asked: list[str] = []

    async def dated(league, day):
        asked.append(league)
        return b'{"events": []}'

    def build_with_fakes(*args, **kwargs):
        served.append(real_build(*args, **kwargs, environ={}, start_site=FakeSites(), agenda_fetch=calendars,
                                 sports_fetch=_SportsScript(), sports_day_fetch=dated,
                                 nws_fetch=_NwsScript(), forecast_reply=_OpenMeteoScript("forecast"),
                                 air_reply=_OpenMeteoScript("air_quality")))
        return served[0]

    monkeypatch.setattr(main, "build_services", build_with_fakes)
    monkeypatch.setattr(main, "_start_site", FakeSites())
    clock = FakeClock(START)
    cfg = _cfg(tmp_path)
    serving = asyncio.create_task(main._serve(cfg, _boot(cfg), None, "1", clock, inline_pool(),
                                              RenderMonitor(clock)))
    try:
        await settle()

        assert set(calendars.days) == {21, 22}
        assert set(asked) == {"nba"}
    finally:
        await served[0].runner.shutdown()  # the way a signal stops it: cancelling would strand its queue read
        await serving
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().remove_signal_handler(sig)

"""The NWS poller: polling cadence, the staleness cutoff, and the virtual entity it serves."""

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path

import pytest

from director.config import LocationConfig
from director.nws.fetch import NwsFetchFailed, NwsReply, alerts_url, points_url
from director.nws.poller import POLL_S, STALE_S, NwsAlerts
from tests.fakes import FakeClock, settle

START = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)
FIXTURES = Path(__file__).parent / "fixtures" / "nws"
MIXED = (FIXTURES / "alerts_mixed.json").read_bytes()
NONE = (FIXTURES / "alerts_none.json").read_bytes()
HOME = LocationConfig(lat=41.0, lon=-122.4, tz="America/Los_Angeles")
MOVED = LocationConfig(lat=41.2, lon=-122.6, tz="America/Denver")
URL = alerts_url(HOME.lat, HOME.lon)


POINTS = points_url(HOME.lat, HOME.lon)


class Script:
    """A fake NwsFetch: replies in order (a reply, or an exception to raise); the last one repeats. The coverage
    check (the points URL) is answered from `points` (covered by default) and kept out of `calls`."""

    def __init__(self, *replies, points=NwsReply(200, b"{}")) -> None:
        self.replies = list(replies)
        self.points = [points] if not isinstance(points, list) else points
        self.calls: list[str] = []
        self.point_calls: list[str] = []

    async def __call__(self, url: str) -> NwsReply:
        if "/points/" in url:
            self.point_calls.append(url)
            reply = self.points[min(len(self.point_calls), len(self.points)) - 1]
            if isinstance(reply, Exception):
                raise reply
            return reply
        self.calls.append(url)
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


class Rig:
    def __init__(self, fetch, wanted=True) -> None:
        self.clock = FakeClock(START)
        self.wanted = wanted
        self.location = HOME
        self.alerts = NwsAlerts(fetch, self.clock, lambda: self.location, lambda: self.wanted)
        self.heard = 0
        self.alerts.add_listener(self._hear)
        self.task: asyncio.Task | None = None

    def _hear(self) -> None:
        self.heard += 1

    async def start(self) -> "Rig":
        self.task = asyncio.create_task(self.alerts.run())
        await settle()
        return self

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


@pytest.fixture
async def rig_for():
    rigs: list[Rig] = []

    async def make(fetch, wanted=True) -> Rig:
        rig = Rig(fetch, wanted)
        rigs.append(rig)
        return await rig.start()

    yield make
    for rig in rigs:
        await rig.stop()


def ok(body: bytes = MIXED) -> NwsReply:
    return NwsReply(200, body)


async def test_nothing_is_fetched_while_no_activity_wants_the_alerts_until_one_does(rig_for):
    fetch = Script(ok())
    rig = await rig_for(fetch, wanted=False)
    await rig.clock.advance(600)
    assert fetch.calls == []
    rig.wanted = True
    rig.alerts.wake()
    await settle()
    assert fetch.calls == [URL]


async def test_it_polls_on_the_interval_while_wanted(rig_for):
    fetch = Script(ok())
    rig = await rig_for(fetch)
    assert len(fetch.calls) == 1
    await rig.clock.advance(POLL_S)
    assert len(fetch.calls) == 2
    await rig.clock.advance(POLL_S * 2)
    assert len(fetch.calls) == 4


async def test_a_reply_becomes_the_entity_with_the_count_as_state_and_notifies_once_per_change(rig_for):
    rig = await rig_for(Script(ok(), ok(), ok(NONE)))
    got = rig.alerts.entity("nws.alerts")
    assert got.state == "5" and len(got.attributes["alerts"]) == 5
    assert rig.heard == 1
    await rig.clock.advance(POLL_S)  # an identical reply
    assert rig.heard == 1
    await rig.clock.advance(POLL_S)
    assert rig.alerts.entity("nws.alerts").state == "0" and rig.heard == 2


async def test_only_the_nws_alerts_id_is_served_and_nothing_before_the_first_reply(rig_for):
    rig = await rig_for(Script(NwsFetchFailed("timeout")))
    assert rig.alerts.entity("nws.alerts") is None
    good = await rig_for(Script(ok()))
    assert good.alerts.entity("nws.other") is None


async def test_a_failure_keeps_the_last_data_until_the_cutoff_then_the_entity_goes_away(rig_for):
    rig = await rig_for(Script(ok(), NwsFetchFailed("timeout")))
    await rig.clock.advance(STALE_S - 1)
    assert rig.alerts.entity("nws.alerts") is not None and rig.heard == 1
    await rig.clock.advance(POLL_S)
    assert rig.alerts.entity("nws.alerts") is None
    assert rig.heard == 2  # told once that it went away
    await rig.clock.advance(POLL_S * 3)
    assert rig.heard == 2


async def test_a_success_after_going_stale_restores_the_entity(rig_for):
    fetch = Script(ok(), *[NwsFetchFailed("timeout")] * 6, ok(NONE))
    rig = await rig_for(fetch)
    await rig.clock.advance(STALE_S + POLL_S)
    assert rig.alerts.entity("nws.alerts") is None
    await rig.clock.advance(POLL_S * 2)
    assert rig.alerts.entity("nws.alerts").state == "0"


async def test_a_non_200_reply_and_bad_json_count_as_failures(rig_for):
    rig = await rig_for(Script(ok(), NwsReply(503, b"down"), NwsReply(200, b"<html>"), ok(NONE)))
    await rig.clock.advance(POLL_S)
    await rig.clock.advance(POLL_S)
    assert rig.alerts.entity("nws.alerts").state == "5"  # still the last good data
    await rig.clock.advance(POLL_S)
    assert rig.alerts.entity("nws.alerts").state == "0"


async def test_a_failure_streak_is_logged_once(rig_for, caplog):
    caplog.set_level(logging.INFO, logger="director.nws.poller")
    rig = await rig_for(Script(NwsFetchFailed("timeout")))
    await rig.clock.advance(POLL_S * 4)
    failures = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(failures) == 1


async def test_a_location_change_drops_the_old_alerts_at_once_and_the_next_poll_uses_the_new_point(rig_for):
    fetch = Script(ok(), ok(NONE))
    rig = await rig_for(fetch)
    assert rig.alerts.entity("nws.alerts").state == "5" and rig.heard == 1
    rig.location = MOVED
    rig.alerts.location_changed()
    assert rig.alerts.entity("nws.alerts") is None
    await settle()
    assert fetch.calls == [URL, alerts_url(MOVED.lat, MOVED.lon)]
    assert rig.alerts.entity("nws.alerts").state == "0"


async def test_listeners_hear_unavailable_when_the_location_changes_while_nothing_is_wanted(rig_for):
    rig = await rig_for(Script(ok()))
    rig.wanted = False
    rig.location = MOVED
    rig.alerts.location_changed()
    await settle()
    assert rig.alerts.entity("nws.alerts") is None
    assert rig.heard == 2  # alerts, then unavailable


class Gate:
    """A fetch that holds each reply until released, so a poll can be in flight across a change."""

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.calls: list[str] = []
        self.release = [asyncio.Event() for _ in replies]

    async def __call__(self, url: str) -> NwsReply:
        if "/points/" in url:
            return NwsReply(200, b"{}")  # covered, at once
        index = len(self.calls)
        self.calls.append(url)
        await self.release[index].wait()
        return self.replies[index]


async def test_a_poll_that_started_at_the_old_point_is_thrown_away_when_it_finishes_after_a_change(rig_for):
    fetch = Gate(ok(MIXED), ok(NONE))
    rig = await rig_for(fetch)
    assert fetch.calls == [URL]  # in flight at the old point
    rig.location = MOVED
    rig.alerts.location_changed()
    fetch.release[0].set()
    await settle()
    assert rig.alerts.entity("nws.alerts") is None  # the old place's alerts never landed
    assert fetch.calls == [URL, alerts_url(MOVED.lat, MOVED.lon)]
    fetch.release[1].set()
    await settle()
    assert rig.alerts.entity("nws.alerts").state == "0"


# ---- coverage ----------------------------------------------------------------------------------------------


async def test_a_point_the_nws_does_not_cover_is_never_asked_for_alerts(rig_for):
    fetch = Script(ok(), points=NwsReply(404, b"{}"))
    rig = await rig_for(fetch)
    assert rig.alerts.covered is False and fetch.calls == [] and rig.alerts.entity("nws.alerts") is None
    await rig.clock.advance(POLL_S * 3)
    assert fetch.calls == [] and len(fetch.point_calls) == 1  # asked once for the location, not every poll


async def test_a_covered_point_is_polled_and_asked_about_once(rig_for):
    fetch = Script(ok())
    rig = await rig_for(fetch)
    await rig.clock.advance(POLL_S * 2)
    assert rig.alerts.covered is True and len(fetch.calls) == 3
    assert fetch.point_calls == [POINTS]


async def test_coverage_is_unknown_until_asked_and_a_failed_check_is_retried_without_blocking_the_alerts(rig_for):
    idle = await rig_for(Script(ok()), wanted=False)
    assert idle.alerts.covered is None
    fetch = Script(ok(), points=[NwsFetchFailed("timeout"), NwsReply(503, b""), NwsReply(200, b"{}")])
    rig = await rig_for(fetch)
    assert rig.alerts.covered is None and len(fetch.calls) == 1  # the alerts still came
    await rig.clock.advance(POLL_S)
    assert rig.alerts.covered is None
    await rig.clock.advance(POLL_S)
    assert rig.alerts.covered is True and len(fetch.point_calls) == 3


async def test_a_location_change_forgets_the_coverage_and_asks_about_the_new_point(rig_for):
    fetch = Script(ok(), points=[NwsReply(404, b"{}"), NwsReply(200, b"{}")])
    rig = await rig_for(fetch)
    assert rig.alerts.covered is False
    rig.location = MOVED
    rig.alerts.location_changed()
    assert rig.alerts.covered is None
    await settle()
    assert rig.alerts.covered is True and fetch.point_calls == [POINTS, points_url(MOVED.lat, MOVED.lon)]
    assert fetch.calls == [alerts_url(MOVED.lat, MOVED.lon)]

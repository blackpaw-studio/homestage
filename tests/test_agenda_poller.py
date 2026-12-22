"""The agenda poller: the `agenda.today` virtual entity, each calendar's cadence, staleness and failures, and
the sources built from settings. No real sleeps."""

import asyncio
import logging
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from director.agenda.build import CalendarSources, NativeFactories
from director.agenda.config import CalDavAccount, IcsLink, PickedCalendar
from director.agenda.events import Event, from_attr
from director.agenda.ha_source import HaCalendar
from director.agenda.poller import POLL_S, RETRY_S, STALE_S, AgendaPoller
from director.agenda.source import CalendarFailed
from director.ha import EntityData, HaUnavailable
from tests.fakes import FakeClock, settle

NY = ZoneInfo("America/New_York")
START = datetime(2026, 12, 21, 7, 0, tzinfo=NY)  # a Monday morning
AGENDA = "agenda.today"
FAMILY, WORK = "calendar.family", "calendar.work"


def row(summary: str, start: str, end: str) -> dict:
    return {"summary": summary, "start": f"2026-12-21T{start}:00-05:00", "end": f"2026-12-21T{end}:00-05:00"}


DAY = {FAMILY: {"events": [row("Dentist", "09:00", "10:00"), row("Lunch", "12:00", "13:00")]},
       WORK: {"events": [{"summary": "Holiday", "start": "2026-12-21", "end": "2026-12-22"}]}}


class Script:
    """A fake fetch: replies in order (a response, or an exception to raise); the last one repeats."""

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[tuple[str, ...], datetime, datetime]] = []

    async def __call__(self, calendars, start, end):
        self.calls.append((tuple(calendars), start, end))
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


ICS_POLL_S, ICS_STALE_S = 900.0, 2700.0


def event(summary: str, start: int = 15, end: int = 16) -> Event:
    return Event(summary, datetime(2026, 12, 21, start, tzinfo=NY), datetime(2026, 12, 21, end, tzinfo=NY), False)


class Link:
    """A fake native source: replies in order (events, an exception to raise, or an Event to wait on until it
    is set); the last one repeats."""

    native = True

    def __init__(self, id: str, *replies, poll_s: float = ICS_POLL_S, stale_s: float = ICS_STALE_S) -> None:
        self.id, self.poll_s, self.stale_s = id, poll_s, stale_s
        self.replies = list(replies)
        self.calls = 0
        self.cancelled = 0

    async def fetch(self, start, end, tz):
        self.calls += 1
        reply = self.replies[min(self.calls, len(self.replies)) - 1]
        if isinstance(reply, asyncio.Event):
            try:
                await reply.wait()
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
            return (event("Late"),)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def signature(self):
        return self.id


class Rig:
    def __init__(self, fetch, start=START, calendars=(FAMILY, WORK), wanted=True, links=()) -> None:
        self.clock = FakeClock(start)
        self.wanted = wanted
        self.calendars = tuple(calendars)
        self.states: dict[str, EntityData] = {c: EntityData("off", {}) for c in self.calendars}
        self.links = tuple(links)

        async def as_ha(asked, start, end):  # HA leaves unavailable entities out of the call, then refuses it
            if any((s := self.states.get(c)) is not None and s.state == "unavailable" for c in asked):
                raise HaUnavailable("Service call did not match any entities")
            return await fetch(asked, start, end)

        built = CalendarSources(lambda: SimpleNamespace(calendars=self.calendars, calendar_sources=()), as_ha,
                                self.states.get, NativeFactories())
        self.poller = AgendaPoller(lambda: built() + self.links, self.clock, NY, lambda: self.wanted)
        self.heard = 0
        self.poller.add_listener(self._hear)
        self.task: asyncio.Task | None = None

    def _hear(self) -> None:
        self.heard += 1

    async def start(self) -> "Rig":
        self.task = asyncio.create_task(self.poller.run())
        await settle()
        return self

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def read(self) -> EntityData | None:
        return self.poller.entity(AGENDA)

    def titles(self) -> list[str]:
        data = self.read()
        return [from_attr(e, NY).summary for e in data.attributes["events"]]


@pytest.fixture
async def rig_for():
    rigs: list[Rig] = []

    async def make(fetch, **kw) -> Rig:
        rig = Rig(fetch, **kw)
        rigs.append(rig)
        return await rig.start()

    yield make
    for rig in rigs:
        await rig.stop()


async def test_it_fetches_the_local_day_for_every_listed_calendar(rig_for):
    script = Script(DAY)
    await rig_for(script)
    assert [calendars for calendars, *_ in script.calls] == [(FAMILY,), (WORK,)]
    day = (datetime(2026, 12, 21, 0, 0, tzinfo=NY), datetime(2026, 12, 22, 0, 0, tzinfo=NY))
    assert all((start, end) == day for _, start, end in script.calls)


async def test_the_entity_lists_the_days_events_and_counts_the_unended_ones(rig_for):
    rig = await rig_for(Script(DAY))
    assert rig.read().state == "3"
    assert rig.titles() == ["Holiday", "Dentist", "Lunch"]
    assert from_attr(rig.read().attributes["events"][1], NY).start == datetime(2026, 12, 21, 9, 0, tzinfo=NY)


async def test_the_count_drops_as_events_end_and_listeners_hear_it_at_each_end(rig_for):
    script = Script(DAY)
    rig = await rig_for(script)
    heard = rig.heard
    await rig.clock.advance_to(datetime(2026, 12, 21, 10, 0, tzinfo=NY))
    assert rig.read().state == "2" and rig.heard > heard  # Dentist ended exactly now
    heard = rig.heard
    await rig.clock.advance_to(datetime(2026, 12, 21, 13, 0, tzinfo=NY))
    assert rig.read().state == "1" and rig.heard > heard
    assert rig.titles() == ["Holiday", "Dentist", "Lunch"]  # past events stay in the list; the card filters them


async def test_it_polls_again_every_five_minutes(rig_for):
    script = Script(DAY)
    rig = await rig_for(script)
    await rig.clock.advance(POLL_S - 1)
    assert len(script.calls) == 2
    await rig.clock.advance(1)
    assert len(script.calls) == 4


async def test_the_day_rolls_at_local_midnight(rig_for):
    tomorrow = {FAMILY: {"events": [{"summary": "Breakfast", "start": "2026-12-22T08:00:00-05:00",
                                     "end": "2026-12-22T09:00:00-05:00"}]}}
    script = Script(DAY, tomorrow)
    rig = await rig_for(script, start=datetime(2026, 12, 21, 23, 58, tzinfo=NY), calendars=(FAMILY,))
    await rig.clock.advance_to(datetime(2026, 12, 22, 0, 0, tzinfo=NY))
    assert len(script.calls) == 2
    assert script.calls[1][1] == datetime(2026, 12, 22, 0, 0, tzinfo=NY)
    assert rig.titles() == ["Breakfast"]


async def test_yesterdays_events_are_never_shown_while_the_midnight_fetch_is_pending(rig_for):
    script = Script(DAY, HaUnavailable("down"))
    rig = await rig_for(script, start=datetime(2026, 12, 21, 23, 58, tzinfo=NY))
    await rig.clock.advance_to(datetime(2026, 12, 22, 0, 0, tzinfo=NY))
    assert rig.read().state == "0" and rig.titles() == []


async def test_a_failed_fetch_keeps_the_last_list_for_fifteen_minutes_then_empties(rig_for, caplog):
    script = Script(DAY, DAY, HaUnavailable("down"))
    rig = await rig_for(script)
    with caplog.at_level(logging.WARNING):
        await rig.clock.advance(STALE_S - 1)
        assert rig.titles() == ["Holiday", "Dentist", "Lunch"]
        await rig.clock.advance(1)
    assert rig.read().state == "0" and rig.titles() == []
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2  # once per calendar per streak


async def test_a_good_fetch_after_failures_restores_the_list(rig_for):
    script = Script(DAY, HaUnavailable("down"), DAY)
    rig = await rig_for(script, calendars=(FAMILY,))
    await rig.clock.advance(POLL_S)
    await rig.clock.advance(POLL_S)
    assert rig.read().state == "2"


async def test_nothing_is_fetched_while_unwanted_and_a_wake_starts_it(rig_for):
    script = Script(DAY)
    rig = await rig_for(script, wanted=False)
    await rig.clock.advance(POLL_S * 3)
    assert script.calls == []
    rig.wanted = True
    rig.poller.wake()
    await settle()
    assert len(script.calls) == 2 and rig.read().state == "3"


async def test_a_listed_calendar_changing_state_refetches_but_an_unlisted_one_does_not(rig_for):
    script = Script(DAY)
    rig = await rig_for(script)
    rig.poller.ha_changed()
    await settle()
    assert len(script.calls) == 2  # nothing changed since the fetch
    rig.states[FAMILY] = EntityData("on", {"message": "Dentist"})
    rig.states["light.kitchen"] = EntityData("on", {})
    rig.poller.ha_changed()
    await settle()
    assert [c for c, *_ in script.calls[2:]] == [(FAMILY,)]
    rig.poller.ha_changed()
    await settle()
    assert len(script.calls) == 3  # the same state again is not a change


async def test_a_calendar_changing_only_an_attribute_refetches(rig_for):
    script = Script(DAY)
    rig = await rig_for(script)
    rig.states[FAMILY] = EntityData("off", {"message": "Lunch", "start_time": "2026-12-21 12:00:00"})
    rig.poller.ha_changed()
    await settle()
    assert len(script.calls) == 3


async def test_a_missing_calendar_is_skipped_and_logged_once(rig_for, caplog):
    script = Script(DAY)
    with caplog.at_level(logging.WARNING):
        rig = await rig_for(script)
        del rig.states[WORK]
        await rig.clock.advance(POLL_S)
        await rig.clock.advance(POLL_S)
    assert [c for c, *_ in script.calls[2:]] == [(FAMILY,), (FAMILY,)]
    assert len([r for r in caplog.records if WORK in r.getMessage()]) == 1


async def test_with_no_listed_calendar_known_yet_the_last_list_is_kept_like_a_failed_fetch(rig_for):
    script = Script(DAY)
    rig = await rig_for(script)
    rig.states.clear()  # HA is mid-reconnect: no calendar state is known
    await rig.clock.advance(POLL_S)
    assert len(script.calls) == 2 and rig.read().state == "3"


async def test_the_entity_is_unknown_before_the_first_fetch_and_for_calendars_not_fetched_yet(rig_for):
    script = Script(DAY)
    rig = Rig(script, calendars=(FAMILY,))
    assert rig.read() is None
    await rig.start()
    assert rig.read() is not None
    rig.calendars = (WORK,)
    rig.states[WORK] = EntityData("off", {})
    assert rig.read() is None  # nothing is known about this one yet
    rig.poller.wake()
    await settle()
    assert rig.titles() == ["Holiday"]
    await rig.stop()


async def test_other_entity_ids_are_not_served(rig_for):
    rig = await rig_for(Script(DAY))
    assert rig.poller.entity("agenda.tomorrow") is None


async def test_a_broken_listener_does_not_stop_the_poller(rig_for):
    script = Script(DAY)
    rig = Rig(script)

    def boom():
        raise RuntimeError("listener")

    rig.poller.add_listener(boom)
    await rig.start()
    await rig.clock.advance(POLL_S)
    assert len(script.calls) == 4
    await rig.stop()


async def test_the_entity_data_is_an_immutable_snapshot(rig_for):
    rig = await rig_for(Script(DAY))
    data = rig.read()
    with pytest.raises(TypeError):
        data.attributes["events"] = []  # type: ignore[index]


async def test_a_refused_fetch_is_not_retried_by_every_unrelated_ha_change(rig_for):
    script = Script(DAY, HaUnavailable("calendar unavailable"))
    rig = await rig_for(script, calendars=(FAMILY,))
    rig.states[FAMILY] = EntityData("on", {})  # the calendar changes: one refetch, which HA refuses
    rig.poller.ha_changed()
    await settle()
    attempted = len(script.calls)
    assert attempted == 2
    for _ in range(5):  # HA pushes of the same calendar state, as it does for any other entity's change
        rig.poller.ha_changed()
        await settle()
    assert len(script.calls) == attempted


async def test_the_poller_announces_when_the_last_good_list_goes_stale(rig_for):
    # Fetched at 9:56; the 10:00 event end re-times the polls to 10:00, 10:05, 10:10, 10:15, none of them at the
    # 10:11 mark where the list turns stale.
    rig = await rig_for(Script(DAY, DAY, HaUnavailable("down")), start=datetime(2026, 12, 21, 9, 56, tzinfo=NY))
    await rig.clock.advance_to(datetime(2026, 12, 21, 10, 10, 59, tzinfo=NY))
    assert rig.read().state == "2" and rig.titles()
    heard = rig.heard
    await rig.clock.advance(1)  # 15 minutes since the last good fetch
    assert rig.read().state == "0" and rig.heard > heard


async def test_a_wake_during_a_fetch_is_not_lost(rig_for):
    gate = asyncio.Event()

    class Slow(Script):
        async def __call__(self, calendars, start, end):
            await gate.wait()
            return await super().__call__(calendars, start, end)

    script = Slow(DAY)
    rig = await rig_for(script, calendars=(FAMILY,))  # the first fetch is parked on the gate
    rig.poller.wake()  # something changed while it was in flight
    gate.set()
    await settle()
    assert len(script.calls) == 2


async def test_a_failed_fetch_is_reported_per_calendar_until_one_succeeds(rig_for):
    down = HaUnavailable("no response")
    rig = await rig_for(Script(down, down, DAY))
    assert rig.poller.errors() == {FAMILY: "no response", WORK: "no response"}
    await rig.clock.advance(POLL_S)
    await settle()
    assert rig.poller.errors() == {}


async def test_a_calendar_home_assistant_lacks_is_reported_as_not_found(rig_for):
    rig = await rig_for(Script(DAY))
    rig.calendars = (FAMILY, "calendar.gone")
    assert rig.poller.errors() == {"calendar.gone": "not found"}


async def test_fetch_errors_are_dropped_once_nothing_wants_the_agenda(rig_for):
    rig = await rig_for(Script(HaUnavailable("no response")))
    rig.wanted = False
    rig.poller.wake()
    await settle()
    assert rig.poller.errors() == {}


async def test_a_calendar_left_out_of_the_response_or_unavailable_is_reported(rig_for):
    rig = await rig_for(Script({FAMILY: DAY[FAMILY]}))
    assert rig.poller.errors() == {WORK: "no events returned"}
    assert rig.titles() == ["Dentist", "Lunch"]
    rig.states[FAMILY] = EntityData("unavailable", {})
    rig.poller.ha_changed()
    await settle()
    assert rig.poller.errors() == {FAMILY: "unavailable", WORK: "no events returned"}


async def test_a_refused_calendar_is_the_only_one_blamed(rig_for):
    async def fetch(calendars, start, end):
        if WORK in calendars:
            raise HaUnavailable("refused")
        return {c: DAY[c] for c in calendars}

    rig = await rig_for(fetch)
    assert rig.poller.errors() == {WORK: "refused"}
    assert rig.titles() == ["Dentist", "Lunch"]


async def test_reconnecting_to_ha_retries_a_failed_fetch_but_other_pushes_do_not(rig_for):
    fetch = Script(HaUnavailable("disconnected"), DAY)
    rig = await rig_for(fetch, calendars=(FAMILY,))
    rig.poller.ha_changed()
    await settle()
    assert len(fetch.calls) == 1
    states = dict(rig.states)
    rig.states.clear()  # HA gone: it knows nothing
    rig.poller.ha_changed()
    rig.states.update(states)
    rig.poller.ha_changed()
    await settle()
    assert len(fetch.calls) == 2 and rig.poller.errors() == {}


# ---- each calendar on its own ------------------------------------------------------------------


async def test_a_failing_calendar_keeps_its_own_last_events_while_others_update(rig_for):
    broken = Link("family", (event("Recital"),), CalendarFailed("auth failed"), poll_s=POLL_S)
    working = Link("work", (event("Standup"),), (event("Review"),), poll_s=POLL_S)
    rig = await rig_for(Script(DAY), calendars=(), links=(broken, working))
    await rig.clock.advance(POLL_S)
    assert rig.titles() == ["Recital", "Review"]
    assert rig.poller.errors() == {"family": "auth failed"}


async def test_a_hung_feed_never_delays_the_others(rig_for):
    hung = Link("slow", asyncio.Event())
    quick = Link("quick", (event("Standup"),), (event("Review"),), poll_s=POLL_S)
    rig = await rig_for(Script(DAY), calendars=(), links=(hung, quick))
    assert rig.titles() == ["Standup"] and rig.heard == 1
    await rig.clock.advance(POLL_S)
    assert rig.titles() == ["Review"] and hung.calls == 1


async def test_each_calendar_is_polled_and_goes_stale_on_its_own_clock(rig_for):
    link = Link("link", (event("Recital"),), CalendarFailed("unreachable"))
    script = Script(DAY, HaUnavailable("down"))
    rig = await rig_for(script, calendars=(FAMILY,), links=(link,))
    await rig.clock.advance(ICS_POLL_S - 1)
    assert link.calls == 1
    assert rig.titles() == ["Dentist", "Lunch", "Recital"]
    await rig.clock.advance(STALE_S - ICS_POLL_S + 1)  # the HA calendar is now too old; the link is not
    assert rig.titles() == ["Recital"] and link.calls == 2
    await rig.clock.advance(ICS_STALE_S - STALE_S)
    assert rig.titles() == []


async def test_a_home_assistant_push_never_refetches_a_link(rig_for):
    link = Link("link", (event("Recital"),))
    rig = await rig_for(Script(DAY), links=(link,))
    rig.states[FAMILY] = EntityData("on", {})
    rig.poller.ha_changed()
    await settle()
    assert link.calls == 1


async def test_links_keep_updating_while_home_assistant_is_down(rig_for):
    link = Link("link", (event("Recital"),), (event("Moved"),), poll_s=POLL_S)
    rig = await rig_for(Script(DAY, HaUnavailable("disconnected")), calendars=(FAMILY,), links=(link,))
    rig.states.clear()
    rig.poller.ha_changed()
    await rig.clock.advance(POLL_S)
    assert rig.titles() == ["Dentist", "Lunch", "Moved"]


async def test_an_event_ending_and_a_settings_save_refetch_every_calendar(rig_for):
    link = Link("link", (event("Recital"),))
    rig = await rig_for(Script(DAY), start=datetime(2026, 12, 21, 9, 59, tzinfo=NY), links=(link,))
    await rig.clock.advance_to(datetime(2026, 12, 21, 10, 0, tzinfo=NY))  # Dentist ends, long before the link is due
    assert link.calls == 2
    rig.poller.wake()
    await settle()
    assert link.calls == 3


async def test_an_unexpected_error_reads_as_unreachable_and_logs_only_its_type(rig_for, caplog):
    link = Link("link", RuntimeError("https://example.com/private-token"))
    with caplog.at_level(logging.DEBUG):
        rig = await rig_for(Script(DAY), calendars=(), links=(link,))
    assert rig.poller.errors() == {"link": "unreachable"} and rig.read() is None
    assert "RuntimeError" in caplog.text and "private-token" not in caplog.text


async def test_removing_a_calendar_drops_its_events_and_cancels_its_fetch(rig_for):
    hung = Link("slow", asyncio.Event())
    rig = await rig_for(Script(DAY), links=(hung,))
    rig.links = ()
    rig.calendars = (WORK,)
    assert rig.titles() == ["Holiday"]  # at once, with no new fetch
    rig.poller.wake()
    await settle()
    assert hung.cancelled == 1


async def test_fetches_are_cancelled_once_nothing_wants_the_agenda(rig_for):
    hung = Link("slow", (event("Once"),), asyncio.Event())
    rig = await rig_for(Script(DAY), links=(hung,))
    await rig.clock.advance(ICS_POLL_S)
    rig.wanted = False
    rig.poller.wake()
    await settle()
    assert hung.cancelled == 1 and hung.calls == 2


async def test_a_new_link_is_tried_once_while_unwanted_and_keeps_its_error(rig_for):
    script, link = Script(DAY), Link("typo", CalendarFailed("not found"))
    rig = await rig_for(script, wanted=False, links=(link,))
    assert rig.poller.errors() == {"typo": "not found"}
    rig.poller.wake()  # a later settings save
    await rig.clock.advance(ICS_POLL_S * 3)
    assert (link.calls, script.calls, rig.poller.errors()) == (1, [], {"typo": "not found"})


async def test_a_changed_link_is_tried_again_while_unwanted(rig_for):
    rig = await rig_for(Script(DAY), wanted=False, links=(Link("feed", CalendarFailed("not found")),))
    fixed = Link("feed", (event("Now it works"),))
    rig.links = (fixed,)
    rig.poller.wake()
    await settle()
    assert (fixed.calls, rig.poller.errors()) == (1, {})


async def test_a_first_try_in_flight_outlasts_standing_down(rig_for):
    gate = asyncio.Event()
    link = Link("slow", gate)
    rig = await rig_for(Script(DAY), wanted=False, links=(link,))
    rig.poller.wake()
    await settle()
    gate.set()
    await settle()
    assert (link.calls, link.cancelled, rig.titles()[-1]) == (1, 0, "Late")


async def test_a_link_that_had_worked_drops_its_error_once_unwanted(rig_for):
    link = Link("flaky", (event("Fine"),), CalendarFailed("unreachable"))
    rig = await rig_for(Script(DAY), links=(link,))
    await rig.clock.advance(ICS_POLL_S)
    assert rig.poller.errors() == {"flaky": "unreachable"}
    rig.wanted = False
    rig.poller.wake()
    await settle()
    assert (rig.poller.errors(), link.calls) == ({}, 2)


async def test_stopping_the_poller_cancels_its_fetches():
    hung = Link("slow", asyncio.Event())
    rig = await Rig(Script(DAY), links=(hung,)).start()
    await rig.stop()
    assert hung.cancelled == 1


async def test_an_unavailable_calendar_loses_its_events(rig_for):
    rig = await rig_for(Script(DAY))
    rig.states[FAMILY] = EntityData("unavailable", {})
    rig.poller.ha_changed()
    await settle()
    assert rig.titles() == ["Holiday"]


async def test_a_calendar_gone_from_home_assistant_loses_its_events_while_others_remain(rig_for):
    rig = await rig_for(Script(DAY))
    del rig.states[FAMILY]
    rig.poller.ha_changed()
    await settle()
    assert rig.titles() == ["Holiday"]


# ---- retrying a calendar with nothing to show ---------------------------------------------------


async def test_a_calendar_with_nothing_for_today_is_retried_soon_and_backs_off_to_its_poll(rig_for):
    link = Link("link", CalendarFailed("unreachable"))
    rig = await rig_for(Script(DAY), calendars=(), links=(link,))
    calls = 1
    for wait in (RETRY_S, 2 * RETRY_S, 4 * RETRY_S, 8 * RETRY_S, ICS_POLL_S, ICS_POLL_S):
        await rig.clock.advance(wait - 1)
        assert link.calls == calls
        await rig.clock.advance(1)
        calls += 1
        assert link.calls == calls


async def test_one_failed_fetch_at_midnight_is_made_up_within_a_retry(rig_for):
    tomorrow = Event("Breakfast", datetime(2026, 12, 22, 8, tzinfo=NY), datetime(2026, 12, 22, 9, tzinfo=NY), False)
    link = Link("link", (event("Recital"),), CalendarFailed("unreachable"), (tomorrow,))
    rig = await rig_for(Script(DAY), start=datetime(2026, 12, 21, 23, 58, tzinfo=NY), calendars=(), links=(link,))
    await rig.clock.advance_to(datetime(2026, 12, 22, 0, 0, tzinfo=NY))
    assert rig.titles() == []
    await rig.clock.advance(RETRY_S)
    assert rig.titles() == ["Breakfast"]


async def test_a_calendar_still_showing_todays_list_waits_for_its_poll(rig_for):
    link = Link("link", (event("Recital"),), CalendarFailed("unreachable"))
    rig = await rig_for(Script(DAY), calendars=(), links=(link,))
    await rig.clock.advance(ICS_POLL_S)
    assert link.calls == 2
    await rig.clock.advance(ICS_POLL_S - 1)
    assert link.calls == 2


async def test_a_success_starts_the_backoff_over(rig_for):
    failed = CalendarFailed("unreachable")
    link = Link("link", failed, failed, (), failed, poll_s=POLL_S, stale_s=POLL_S)
    rig = await rig_for(Script(DAY), calendars=(), links=(link,))
    await rig.clock.advance(3 * RETRY_S)  # fails, fails, then succeeds
    assert link.calls == 3
    await rig.clock.advance(POLL_S)  # fails again, with that list now stale
    await rig.clock.advance(RETRY_S)
    assert link.calls == 5


# ---- sources built from settings ---------------------------------------------------------------


def built(current, factories) -> CalendarSources:
    return CalendarSources(lambda: current[0], Script(DAY), {}.get, factories)


def native_factories() -> NativeFactories:
    return NativeFactories(ics=lambda link: Link(link.id),
                           caldav=lambda source_id, account, calendar: Link(source_id))


def native(url="https://a.example/x.ics", name="Family", password="pw", picked=("aaa", "bbb")):
    calendars = tuple(PickedCalendar(id=i, url=f"https://dav.example/{i}/", name=i) for i in picked)
    return SimpleNamespace(calendars=(), calendar_sources=(
        IcsLink(id="family", name=name, url=url),
        CalDavAccount(id="icloud", name=name, server="https://dav.example", username="me", password=password,
                      calendars=calendars)))


def test_there_is_one_source_per_calendar_and_each_is_reused_while_its_config_is_unchanged():
    current = [native()]
    sources = built(current, native_factories())
    first = sources()
    assert [s.id for s in first] == ["family", "icloud/aaa", "icloud/bbb"]
    current[0] = native(name="Renamed", picked=("aaa",))
    assert sources() == first[:2]  # the same objects, so they keep their last good events


def test_a_changed_link_or_password_builds_a_new_source():
    current = [native()]
    sources = built(current, native_factories())
    link, one, _ = sources()
    current[0] = native(url="https://b.example/y.ics")
    assert sources()[0] is not link and sources()[1] is one
    current[0] = native(password="changed")
    assert sources()[1] is not one


def test_a_kind_with_no_factory_has_no_sources():
    sources = built([native()], NativeFactories())
    assert sources() == ()


def test_home_assistant_calendars_are_built_as_ha_sources():
    current = [SimpleNamespace(calendars=(FAMILY,), calendar_sources=())]
    (source,) = built(current, NativeFactories())()
    assert isinstance(source, HaCalendar) and source.id == FAMILY

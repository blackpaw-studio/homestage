"""The agenda poller: the `agenda.today` virtual entity, its cadence and its failure handling. No real sleeps."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from director.agenda.events import from_attr
from director.agenda.poller import POLL_S, STALE_S, AgendaPoller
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


class Rig:
    def __init__(self, fetch, start=START, calendars=(FAMILY, WORK), wanted=True) -> None:
        self.clock = FakeClock(start)
        self.wanted = wanted
        self.calendars = tuple(calendars)
        self.states: dict[str, EntityData] = {c: EntityData("off", {}) for c in self.calendars}
        self.poller = AgendaPoller(fetch, self.clock, NY, lambda: self.calendars, lambda: self.wanted,
                                   self.states.get)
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
    (calendars, start, end), = script.calls
    assert calendars == (FAMILY, WORK)
    assert (start, end) == (datetime(2026, 12, 21, 0, 0, tzinfo=NY), datetime(2026, 12, 22, 0, 0, tzinfo=NY))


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
    assert len(script.calls) == 1
    await rig.clock.advance(1)
    assert len(script.calls) == 2


async def test_the_day_rolls_at_local_midnight(rig_for):
    tomorrow = {FAMILY: {"events": [{"summary": "Breakfast", "start": "2026-12-22T08:00:00-05:00",
                                     "end": "2026-12-22T09:00:00-05:00"}]}}
    script = Script(DAY, tomorrow)
    rig = await rig_for(script, start=datetime(2026, 12, 21, 23, 58, tzinfo=NY))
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
    script = Script(DAY, HaUnavailable("down"))
    rig = await rig_for(script)
    with caplog.at_level(logging.WARNING):
        await rig.clock.advance(STALE_S - 1)
        assert rig.titles() == ["Holiday", "Dentist", "Lunch"]
        await rig.clock.advance(1)
    assert rig.read().state == "0" and rig.titles() == []
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1  # once per streak


async def test_a_good_fetch_after_failures_restores_the_list(rig_for):
    script = Script(DAY, HaUnavailable("down"), DAY)
    rig = await rig_for(script)
    await rig.clock.advance(POLL_S)
    await rig.clock.advance(POLL_S)
    assert rig.read().state == "3"


async def test_nothing_is_fetched_while_unwanted_and_a_wake_starts_it(rig_for):
    script = Script(DAY)
    rig = await rig_for(script, wanted=False)
    await rig.clock.advance(POLL_S * 3)
    assert script.calls == []
    rig.wanted = True
    rig.poller.wake()
    await settle()
    assert len(script.calls) == 1 and rig.read().state == "3"


async def test_a_listed_calendar_changing_state_refetches_but_an_unlisted_one_does_not(rig_for):
    script = Script(DAY)
    rig = await rig_for(script)
    rig.poller.ha_changed()
    await settle()
    assert len(script.calls) == 1  # nothing changed since the fetch
    rig.states[FAMILY] = EntityData("on", {"message": "Dentist"})
    rig.states["light.kitchen"] = EntityData("on", {})
    rig.poller.ha_changed()
    await settle()
    assert len(script.calls) == 2
    rig.poller.ha_changed()
    await settle()
    assert len(script.calls) == 2  # the same state again is not a change


async def test_a_calendar_changing_only_an_attribute_refetches(rig_for):
    script = Script(DAY)
    rig = await rig_for(script)
    rig.states[FAMILY] = EntityData("off", {"message": "Lunch", "start_time": "2026-12-21 12:00:00"})
    rig.poller.ha_changed()
    await settle()
    assert len(script.calls) == 2


async def test_a_missing_calendar_is_skipped_and_logged_once(rig_for, caplog):
    script = Script(DAY)
    with caplog.at_level(logging.WARNING):
        rig = await rig_for(script)
        del rig.states[WORK]
        await rig.clock.advance(POLL_S)
        await rig.clock.advance(POLL_S)
    assert [c for c, *_ in script.calls[1:]] == [(FAMILY,), (FAMILY,)]
    assert len([r for r in caplog.records if WORK in r.getMessage()]) == 1


async def test_with_no_listed_calendar_known_yet_the_last_list_is_kept_like_a_failed_fetch(rig_for):
    script = Script(DAY)
    rig = await rig_for(script)
    rig.states.clear()  # HA is mid-reconnect: no calendar state is known
    await rig.clock.advance(POLL_S)
    assert len(script.calls) == 1 and rig.read().state == "3"


async def test_the_entity_is_unknown_before_the_first_fetch_and_after_the_calendars_change(rig_for):
    script = Script(DAY)
    rig = Rig(script)
    assert rig.read() is None
    await rig.start()
    assert rig.read() is not None
    rig.calendars = (WORK,)
    assert rig.read() is None  # the old list belongs to other calendars
    rig.poller.wake()
    await settle()
    assert rig.read() is not None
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
    assert len(script.calls) == 2
    await rig.stop()


async def test_the_entity_data_is_an_immutable_snapshot(rig_for):
    rig = await rig_for(Script(DAY))
    data = rig.read()
    with pytest.raises(TypeError):
        data.attributes["events"] = []  # type: ignore[index]


async def test_a_refused_fetch_is_not_retried_by_every_unrelated_ha_change(rig_for):
    script = Script(DAY, HaUnavailable("calendar unavailable"))
    rig = await rig_for(script)
    rig.states[FAMILY] = EntityData("on", {})  # the calendar changes: one refetch, which HA refuses
    rig.poller.ha_changed()
    await settle()
    attempted = len(script.calls)
    assert attempted == 4  # the first fetch, then the refused batch and each calendar alone
    for _ in range(5):  # HA pushes of the same calendar state, as it does for any other entity's change
        rig.poller.ha_changed()
        await settle()
    assert len(script.calls) == attempted


async def test_the_poller_announces_when_the_last_good_list_goes_stale(rig_for):
    # Fetched at 9:56; the 10:00 event end re-times the polls to 10:00, 10:05, 10:10, 10:15, none of them at the
    # 10:11 mark where the list turns stale.
    rig = await rig_for(Script(DAY, HaUnavailable("down")), start=datetime(2026, 12, 21, 9, 56, tzinfo=NY))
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
    rig = await rig_for(script)  # the first fetch is parked on the gate
    rig.poller.wake()  # something changed while it was in flight
    gate.set()
    await settle()
    assert len(script.calls) == 2


async def test_a_failed_fetch_is_reported_per_calendar_until_one_succeeds(rig_for):
    down = HaUnavailable("no response")
    rig = await rig_for(Script(down, down, down, DAY))  # the batch, then each calendar alone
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

"""Tomorrow's calendars for the briefing card: a second poller that can never hold up, blank or change today's.
Fake clock, fetches and workers: no network, no processes, no sleeping."""

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from director.agenda.build import NativeCalendars, build_agenda, build_tomorrow
from director.agenda.config import IcsLink
from director.agenda.poller import POLL_S, AgendaPoller, DayEvents
from director.agenda.wanted import wants_agenda
from director.briefing.wanted import wants_briefing
from director.ha import EntityData, HaUnavailable
from director.rules import Card, CardSource
from director.settings import EffectiveSettings
from director.user_http import UserHttp
from tests.fakes import FakeClock, settle
from tests.test_agenda_rule import RETRY, SKY
from tests.test_ics_source import Server, Workers, calendar, pool

NY = ZoneInfo("America/New_York")
START = datetime(2026, 12, 21, 7, 0, tzinfo=NY)
CAL = "calendar.family"
LINK = IcsLink(id="feed", name="Feed", url="https://example.com/feed.ics")
FEED = calendar(("Swim", "20261221"), ("Piano", "20261222"))


def idle(entity_id: str) -> EntityData:
    """Every listed HA calendar exists."""
    return EntityData("off", {})


def briefing_card() -> CardSource:
    card = Card.model_validate({"title": "Morning", "layout": "briefing", "briefing": {"temperature_unit": "celsius"}})
    return CardSource(id="morning", name="Morning", kind="card", card=card)


def settings(briefing=True, calendars=(CAL,), links=()) -> EffectiveSettings:
    sources = (SKY, briefing_card()) if briefing else (SKY,)
    return EffectiveSettings(enabled=True, retry=RETRY, sources=sources, rules=(), calendars=calendars,
                             calendar_sources=links)


def answer(start: datetime) -> dict:
    """One event an hour long at 09:00 on whichever day was asked for."""
    at = start.replace(hour=9)
    return {CAL: {"events": [{"summary": f"On {start.day}", "start": at.isoformat(),
                              "end": (at + timedelta(hours=1)).isoformat()}]}}


class Ha:
    """HA's get_events. A fetch for a day other than the clock's behaves as `tomorrow` says."""

    def __init__(self, clock: FakeClock, tomorrow: str = "ok") -> None:
        self.clock, self.tomorrow = clock, tomorrow
        self.calls: list[tuple[datetime, datetime, datetime]] = []  # (asked at, start, end)
        self.never = asyncio.Event()

    async def __call__(self, calendars, start, end):
        now = self.clock.now().astimezone(NY)
        self.calls.append((now, start, end))
        if start.date() != now.date():
            if self.tomorrow == "hang":
                await self.never.wait()
            if self.tomorrow == "fail":
                raise HaUnavailable("down")
            if self.tomorrow == "raise":
                raise RuntimeError("boom")
        return answer(start)

    def todays(self) -> list[tuple[datetime, datetime, datetime]]:
        return [c for c in self.calls if c[1].date() == c[0].date()]


@pytest.fixture
async def running():
    tasks: list[asyncio.Task] = []

    async def run(*pollers: AgendaPoller) -> None:
        tasks.extend(asyncio.create_task(p.run()) for p in pollers)
        await settle()

    yield run
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def tomorrow_poller(current: EffectiveSettings, ha: Ha, **kw) -> AgendaPoller:
    return build_tomorrow(lambda: current, ha, idle, ha.clock, lambda: NY, **kw)


def today_poller(current: EffectiveSettings, ha: Ha, **kw) -> AgendaPoller:
    return build_agenda(lambda: current, ha, idle, ha.clock, lambda: NY, **kw)


@pytest.mark.parametrize(("now", "first", "hours"), [
    (datetime(2026, 12, 21, 7, tzinfo=NY), datetime(2026, 12, 22, tzinfo=NY), 24),
    (datetime(2027, 3, 13, 7, tzinfo=NY), datetime(2027, 3, 14, tzinfo=NY), 23),
    (datetime(2027, 11, 6, 7, tzinfo=NY), datetime(2027, 11, 7, tzinfo=NY), 25),
    (datetime(2027, 1, 31, 7, tzinfo=NY), datetime(2027, 2, 1, tzinfo=NY), 24),
])
async def test_the_window_is_tomorrows_local_day(running, now, first, hours):
    ha = Ha(FakeClock(now))
    await running(tomorrow_poller(settings(), ha))

    [(_, start, end)] = ha.calls

    assert start == first and end.date() == first.date() + timedelta(days=1)
    assert (end.timestamp() - start.timestamp()) / 3600 == hours


async def test_at_midnight_it_moves_on_to_the_new_tomorrow(running):
    ha = Ha(FakeClock(datetime(2026, 12, 21, 23, 58, tzinfo=NY)))
    poller = tomorrow_poller(settings(), ha)
    await running(poller)
    assert [e.summary for e in poller.day_events().events] == ["On 22"]

    await ha.clock.advance_to(datetime(2026, 12, 22, 0, 0, tzinfo=NY))

    assert ha.calls[-1][1] == datetime(2026, 12, 23, tzinfo=NY)
    assert [e.summary for e in poller.day_events().events] == ["On 23"]


async def todays_trace(running, tomorrow: str | None, links=(), native=None) -> tuple:
    """Everything observable about today's poller over a morning, with tomorrow's poller behaving as asked
    (None: there is none)."""
    ha = Ha(FakeClock(START), tomorrow or "ok")
    current = settings(links=links)
    today = today_poller(current, ha, **({"native": native.factories()} if native else {}))
    heard: list = []
    today.add_listener(lambda: heard.append((ha.clock.now(), today.entity("agenda.today").state)))
    pollers = [today]
    if tomorrow is not None:
        kw = {"native": native.tomorrow_factories()} if native else {}
        pollers.insert(0, tomorrow_poller(current, ha, **kw))  # first in line for anything the two share
    await running(*pollers)

    def look() -> tuple:
        entity = today.entity("agenda.today")
        shown = None if entity is None else (entity.state, entity.attributes["events"])
        return shown, dict(today.errors()), today.day_events()

    seen = [look()]
    for _ in range(12):
        await ha.clock.advance(POLL_S)
        seen.append(look())
    return ha.todays(), heard, seen


@pytest.mark.parametrize("behaviour", ["ok", "hang", "fail", "raise"])
async def test_tomorrows_fetch_never_changes_today(running, behaviour):
    assert await todays_trace(running, behaviour) == await todays_trace(running, None)


class Expanding(Workers):
    """Expands today's window at once; with `hang`, never finishes any other day's, whichever worker gets it."""

    def __init__(self, hang: bool) -> None:
        super().__init__(run=True)
        self.hang = hang

    def submit(self, fn, /, *args, **kwargs):
        start = args[2]
        self.run = not self.hang or start.date() == START.date()
        return super().submit(fn, *args, **kwargs)


def native_calendars(clock: FakeClock, tomorrow_hangs: bool) -> NativeCalendars:
    def worker():
        return pool(*(Expanding(tomorrow_hangs) for _ in range(50)), clock=clock)

    # A feed that differs on every download, so every poll has to expand it again.
    bodies = [(200, {}, FEED.replace(b"END:VCALENDAR", f"X-POLL:{n}\r\nEND:VCALENDAR".encode())) for n in range(50)]
    http = UserHttp(transport=Server(*bodies))
    return NativeCalendars(http, *(worker() for _ in range(4)))


async def test_a_link_whose_tomorrow_expansion_hangs_leaves_today_alone(running):
    native = native_calendars(FakeClock(START), tomorrow_hangs=True)

    with_tomorrow = await todays_trace(running, "ok", links=(LINK,), native=native)

    assert with_tomorrow == await todays_trace(running, None, links=(LINK,),
                                               native=native_calendars(FakeClock(START), tomorrow_hangs=False))


async def test_each_day_has_its_own_events_from_every_calendar(running):
    ha = Ha(FakeClock(START))
    native = native_calendars(ha.clock, tomorrow_hangs=False)
    current = settings(links=(LINK,))
    today = today_poller(current, ha, native=native.factories())
    tomorrow = tomorrow_poller(current, ha, native=native.tomorrow_factories())

    await running(today, tomorrow)

    assert [e.summary for e in today.day_events().events] == ["On 21", "Swim"]
    assert [e.summary for e in tomorrow.day_events().events] == ["On 22", "Piano"]


async def test_without_a_briefing_card_tomorrow_fetches_nothing_not_even_a_new_link(running):
    ha = Ha(FakeClock(START))
    feed = Server((200, {}, FEED))
    native = NativeCalendars(UserHttp(transport=feed), *(pool(Workers(run=True), clock=ha.clock) for _ in range(4)))
    poller = tomorrow_poller(settings(briefing=False, links=(LINK,)), ha, native=native.tomorrow_factories())
    await running(poller)

    poller.wake()
    await ha.clock.advance(3600)

    assert ha.calls == [] and feed.asked == []
    assert poller.day_events() == DayEvents((), 0, 0)


async def test_adding_and_removing_the_card_starts_and_stops_tomorrow(running):
    ha = Ha(FakeClock(START))
    current = [settings(briefing=False)]
    poller = build_tomorrow(lambda: current[0], ha, idle, ha.clock, lambda: NY)
    await running(poller)

    current[0] = settings()
    poller.wake()
    await settle()
    assert len(ha.calls) == 1

    current[0] = settings(briefing=False)
    poller.wake()
    await ha.clock.advance(3600)
    assert len(ha.calls) == 1


async def test_day_events_counts_the_calendars_that_loaded_until_they_go_stale(running):
    ha = Ha(FakeClock(START))
    current = settings(calendars=(CAL, "calendar.work"))
    replies = [True, False]

    async def fetch(calendars, start, end):
        if tuple(calendars) == ("calendar.work",):
            raise HaUnavailable("down")
        if not replies[0]:
            raise HaUnavailable("down")
        return await ha(calendars, start, end)

    poller = build_agenda(lambda: current, fetch, idle, ha.clock, lambda: NY)
    await running(poller)
    assert (poller.day_events().loaded, poller.day_events().listed) == (1, 2)

    replies[0] = False
    await ha.clock.advance(3600)

    assert poller.day_events() == DayEvents((), 0, 2)


def test_a_briefing_card_alone_wants_the_calendars():
    assert wants_briefing(settings()) and wants_agenda(settings())
    assert not wants_briefing(settings(briefing=False)) and not wants_agenda(settings(briefing=False))
    assert not wants_agenda(settings(calendars=()))


async def test_closing_the_native_calendars_closes_tomorrows_workers_too():
    clock = FakeClock(START)
    workers = [pool(Workers(run=True), clock=clock) for _ in range(4)]
    native = NativeCalendars(UserHttp(transport=Server((200, {}, FEED))), *workers)

    await native.close()

    for worker in workers:
        with pytest.raises(Exception, match="unreachable"):
            await worker(FEED, START, START + timedelta(days=1), NY)


async def test_after_a_good_read_a_failing_tomorrow_retries_at_its_poll_interval(running):
    ha = Ha(FakeClock(START))
    poller = tomorrow_poller(settings(), ha)
    await running(poller)
    ha.tomorrow = "fail"

    for _ in range(int(2 * POLL_S / 60)):  # a minute at a time: the retry a calendar with nothing to show would get
        await ha.clock.advance(60)

    assert [(at - START).total_seconds() for at, _, _ in ha.calls] == [0, POLL_S, 2 * POLL_S]
    assert [e.summary for e in poller.day_events().events] == ["On 22"]

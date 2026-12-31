"""The `agenda.today` virtual entity: today's calendar events, polled while an agenda rule or activity wants them.

The state is the count of events that haven't ended (computed when read, so it falls as time passes) and the
`events` attribute lists the whole local day, all-day first, as `events.to_attr` dicts.

Each calendar (`CalendarSource`) is fetched on its own schedule and keeps its own last good events and error, so
a slow or failing one never holds up or blanks the others. A calendar is fetched again when its poll interval
passes, when its signature changes on an HA push, and with all the others on a settings save, at an event's end
and at local midnight. A calendar's last good events last for its `stale_s`, then it contributes nothing; while
it has none for today, a failed fetch is retried after RETRY_S, doubling up to the poll interval. Each calendar's
record is frozen and the whole mapping is swapped by reference, so a render on another thread never sees a
half-written list.

With `days_ahead` the poller reads a later day instead: the briefing card's tomorrow is a second poller, so nothing
it does can hold up or change today's.

While nothing wants the agenda there is no polling, except that a new or changed link or CalDAV calendar is
tried once, so a mistyped one shows its error.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from itertools import chain
from types import MappingProxyType

from director.activities.model import AGENDA_TODAY
from director.agenda.events import Event, day_bounds, merge, next_end, to_attr, unended
from director.agenda.source import CalendarFailed, CalendarSource
from director.clock import Clock
from director.ha import EntityData

_LOGGER = logging.getLogger(__name__)

POLL_S = 300.0  # also the longest the poller sleeps
STALE_S = 900.0
RETRY_S = 60.0  # the first retry of a calendar with nothing to show for today
MAX_DOUBLINGS = 10  # far past any poll interval; keeps a long streak's backoff from overflowing

Listener = Callable[[], None]
# (calendar entity ids, local day start, local day end) -> HA's get_events response. Raises HaUnavailable.
Fetch = Callable[[Sequence[str], datetime, datetime], Awaitable[object]]
CalendarState = Callable[[str], EntityData | None]


@dataclass(frozen=True)
class _Good:
    events: tuple[Event, ...]
    day: date  # the local day they are for
    at: float  # the clock's monotonic time of the fetch that brought them
    read: bool = True  # False for the empty list left when a failure drops the events


@dataclass(frozen=True)
class _Calendar:
    source: CalendarSource
    asked: bool = True  # fetch as soon as none is in flight
    due: float = 0.0  # the clock's monotonic time of the next poll
    seen: Hashable = None  # the source's signature when it was last fetched
    good: _Good | None = None
    error: str | None = None
    failing: bool = False  # this streak of failures is already logged
    retries: int = 0  # failures in a row with nothing to show for today


@dataclass(frozen=True)
class DayEvents:
    events: tuple[Event, ...]  # the whole day's, ended ones too
    loaded: int  # calendars with a current, real read
    listed: int


class AgendaPoller:
    def __init__(self, sources: Callable[[], tuple[CalendarSource, ...]], clock: Clock,
                 zone: tzinfo | Callable[[], tzinfo], wanted: Callable[[], bool], days_ahead: int = 0) -> None:
        self._days_ahead = days_ahead
        self._sources = sources
        self._clock = clock
        self._zone = zone if callable(zone) else (lambda: zone)
        self._wanted = wanted
        self._calendars: Mapping[str, _Calendar] = MappingProxyType({})  # by source id
        self._running: dict[str, asyncio.Task] = {}  # the fetch in flight, by source id
        self._tasks: set[asyncio.Task] = set()  # cancelled ones too, until they have finished
        self._edge: datetime | None = None  # the next event end or midnight: everything is refetched then
        self._announced: tuple | None = None  # what listeners last heard
        self._listeners: dict[int, Listener] = {}
        self._listener_ids = 0
        self._stir = asyncio.Event()

    def entity(self, entity_id: str) -> EntityData | None:
        """Today's events, None until one of the listed calendars has been fetched."""
        if entity_id != AGENDA_TODAY:
            return None
        goods = [(c.source, c.good) for c in self._listed() if c.good is not None]
        if not goods:
            return None
        events = self._merged(goods)
        return EntityData(str(len(unended(events, self._clock.now()))),
                          MappingProxyType({"events": [to_attr(e) for e in events]}))

    def day_events(self) -> DayEvents:
        """The day's events, and how many of the listed calendars they really come from."""
        day, now = self._day(), self._clock.monotonic()
        goods = [(c.source, c.good) for c in self._listed() if c.good is not None]
        loaded = sum(good.read and self._current(source, good, day, now) for source, good in goods)
        return DayEvents(self._merged(goods), loaded, len(self._sources()))

    def errors(self) -> Mapping[str, str]:
        """Why each listed calendar couldn't be loaded; empty when all are fine."""
        calendars = self._calendars
        found: dict[str, str] = {}
        for source in self._sources():
            # A source may know it is broken without being fetched (HA no longer has the entity).
            live = getattr(source, "problem", None)
            record = calendars.get(source.id)
            error = (live() if live else None) or (
                record.error if record is not None and record.source is source else None)
            if error is not None:
                found[source.id] = error
        return found

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` when `entity()` would answer differently. Returns a function that removes it."""
        self._listener_ids += 1
        key = self._listener_ids
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    def wake(self) -> None:
        """Fetch every calendar again now: what is wanted, or which calendars, may have changed."""
        self._ask(lambda _: True)
        self._stir.set()

    def ha_changed(self) -> None:
        """HA reported a change somewhere: refetch the calendars whose signature differs."""
        self._ask(lambda c: c.source.signature() != c.seen)
        self._stir.set()

    async def run(self) -> None:
        try:
            while True:
                # Cleared before anything is read, so a wake from here on makes the next pause return at once.
                self._stir.clear()
                self._sync()
                if self._edge is not None and self._clock.now() >= self._edge:
                    self._ask(lambda _: True)
                if self._wanted():
                    self._launch_due()
                else:
                    self._stand_down()
                    self._launch(self._untried)
                self._announce()
                await self._pause()
        finally:
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def _local(self) -> tzinfo:
        return self._zone()

    def _today(self) -> date:
        return self._clock.now().astimezone(self._local()).date()

    def _day(self) -> date:
        """The day this poller reads."""
        return self._today() + timedelta(days=self._days_ahead)

    def _listed(self) -> tuple[_Calendar, ...]:
        """The records of the calendars listed now (a rebuilt source starts without one)."""
        calendars = self._calendars
        return tuple(c for source in self._sources()
                     if (c := calendars.get(source.id)) is not None and c.source is source)

    def _merged(self, goods: Sequence[tuple[CalendarSource, _Good]]) -> tuple[Event, ...]:
        """The day's events from every list that is still for that day and not yet stale."""
        day, now = self._day(), self._clock.monotonic()
        current = (good.events for source, good in goods if self._current(source, good, day, now))
        return merge(chain.from_iterable(current), self._local(), day)

    @staticmethod
    def _current(source: CalendarSource, good: _Good, today: date, now: float) -> bool:
        return good.day == today and now - good.at < source.stale_s

    def _ask(self, which: Callable[[_Calendar], bool]) -> None:
        self._calendars = MappingProxyType(
            {key: replace(c, asked=True) if which(c) else c for key, c in self._calendars.items()})

    def _record(self, source: CalendarSource, **changes: object) -> None:
        """Change a calendar's record, unless the source has since been removed or rebuilt."""
        record = self._calendars.get(source.id)
        if record is not None and record.source is source:
            self._calendars = MappingProxyType({**self._calendars, source.id: replace(record, **changes)})

    def _sync(self) -> None:
        """Make the records match the listed sources, dropping the fetches of those that are gone."""
        old = self._calendars
        new = {s.id: old[s.id] if s.id in old and old[s.id].source is s else _Calendar(s)
               for s in self._sources()}
        for key in old:
            if key not in new or new[key].source is not old[key].source:
                self._cancel(key)
        self._calendars = MappingProxyType(new)

    def _cancel(self, key: str) -> None:
        task = self._running.pop(key, None)
        if task is not None:
            task.cancel()

    def _stand_down(self) -> None:
        """Nothing reads the agenda: stop polling and forget the errors, keeping the last good lists. A native
        calendar that has never loaded is left to finish its try, and keeps that try's error."""
        for key in tuple(self._running):
            if not self._unproven(self._calendars[key]):
                self._cancel(key)
        self._calendars = MappingProxyType(
            {key: replace(c, asked=True, error=c.error if self._unproven(c) else None)
             for key, c in self._calendars.items()})

    @staticmethod
    def _unproven(record: _Calendar) -> bool:
        """A link or CalDAV calendar, typed by the user, that has not loaded yet."""
        return record.source.native and record.good is None

    def _untried(self, record: _Calendar) -> bool:
        return self._unproven(record) and record.error is None

    def _busy(self, key: str) -> bool:
        task = self._running.get(key)
        return task is not None and not task.done()

    def _launch_due(self) -> None:
        now = self._clock.monotonic()
        self._launch(lambda c: c.asked or now >= c.due)

    def _launch(self, which: Callable[[_Calendar], bool]) -> None:
        for key, record in self._calendars.items():
            if self._busy(key) or not which(record):
                continue
            source = record.source
            # Seen before the fetch, whatever its outcome: a refused fetch must not be retried by every later
            # HA push of the same state (the next poll retries it).
            self._record(source, asked=False, seen=source.signature())
            task = asyncio.create_task(self._fetch(source))
            self._running[key] = task
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            task.add_done_callback(lambda _: self._stir.set())  # publish this result without waiting for others

    async def _fetch(self, source: CalendarSource) -> None:
        # No timeout here: each source bounds its own I/O, and may rightly wait its turn on a shared worker.
        zone, day = self._local(), self._day()
        start, end = day_bounds(day, zone)
        try:
            events = await source.fetch(start, end, zone)
        except CalendarFailed as failed:
            self._failed(source, failed, day)
        except Exception as exc:  # the message may hold a link or a credential: log the type only
            self._failed(source, CalendarFailed("unreachable"), day, detail=f" ({type(exc).__name__})")
        else:
            self._succeeded(source, events, day)

    def _succeeded(self, source: CalendarSource, events: tuple[Event, ...], day: date) -> None:
        record = self._calendars.get(source.id)
        if record is not None and record.failing:
            _LOGGER.info("Calendar %s fetch recovered", source.id)
        now = self._clock.monotonic()
        self._record(source, good=_Good(events, day, now), due=now + source.poll_s, error=None, failing=False,
                     retries=0)

    def _failed(self, source: CalendarSource, failed: CalendarFailed, day: date, detail: str = "") -> None:
        record = self._calendars.get(source.id)
        if record is None or record.source is not source:
            return
        if not record.failing:
            _LOGGER.warning("Calendar %s fetch failed: %s%s", source.id, failed.reason, detail)
        now = self._clock.monotonic()
        good = _Good((), day, now, read=False) if failed.drop else record.good
        shown = good is not None and good.read and self._current(source, good, self._day(), now)
        retries = 0 if shown else record.retries + 1
        wait = source.poll_s if shown else min(source.poll_s, RETRY_S * 2 ** min(retries - 1, MAX_DOUBLINGS))
        self._record(source, good=good, due=now + wait, error=failed.reason, failing=True, retries=retries)

    async def _pause(self) -> None:
        """Wait for the next poll, event end, midnight or staleness, or a stir: whichever is first."""
        stirred = asyncio.create_task(self._stir.wait())
        timer = asyncio.create_task(self._clock.sleep(self._sleep_s()))
        try:
            await asyncio.wait({stirred, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (stirred, timer):
                task.cancel()
            await asyncio.gather(stirred, timer, return_exceptions=True)

    def _sleep_s(self) -> float:
        """Seconds until something can next change; also notes the next refetch-everything edge."""
        now, mono = self._clock.now(), self._clock.monotonic()
        goods = [(c.source, c.good) for c in self._calendars.values() if c.good is not None]
        _, midnight = day_bounds(self._today(), self._local())
        end = next_end(self._merged(goods), now)
        self._edge = midnight if end is None else min(midnight, end)
        polls = (c.due - mono for key, c in self._calendars.items() if not self._busy(key))
        stale = (good.at + source.stale_s - mono for source, good in goods)  # going stale changes what is announced
        until = (s for s in chain(polls, stale) if s > 0)
        return max(0.0, min(POLL_S, (self._edge - now).total_seconds(), *until))

    def _announce(self) -> None:
        """Tell the listeners when what `entity()` would answer has changed since they last heard."""
        data = self.entity(AGENDA_TODAY)
        current = None if data is None else (data.state, tuple(map(repr, data.attributes["events"])))
        if current == self._announced:
            return
        self._announced = current
        for listener in tuple(self._listeners.values()):
            try:
                listener()
            except Exception:  # one broken listener must not stop the poller
                _LOGGER.exception("Agenda listener failed")

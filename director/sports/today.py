"""Today's games, fetched by date, for the morning briefing.

ESPN keeps its undated scoreboard (what the score entities read, poller.py) on last night until later in the day, so
the briefing asks for today by date. It is its own poller: nothing here reaches the score entities.

ESPN files games under US Eastern dates, so a local day is asked as every Eastern date it touches (a date range is
refused). A league is fetched only while wanted, every 15 minutes and whenever the local day or zone changes. A failure
retries after a minute, doubling up to the interval, and keeps the last games until three intervals old. Games are
only ever served on the local day they were fetched for.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Protocol
from zoneinfo import ZoneInfo

from director.clock import Clock
from director.ha import EntityData
from director.sports.attributes import team_tracker_entity
from director.sports.fetch import DayFetch, SportsFetchFailed
from director.sports.ids import parse_sports_id
from director.sports.parse import Event, SportsParseError, parse_scoreboard
from director.sports.poller import STALE_AFTER_POLLS, STALE_EDGE_S

_LOGGER = logging.getLogger(__name__)

ESPN_ZONE = ZoneInfo("America/New_York")
POLL_S = 900.0
RETRY_S = 60.0
STALE_S = STALE_AFTER_POLLS * POLL_S

Listener = Callable[[], None]


@dataclass(frozen=True)
class _Day:
    """A local day, and the dates ESPN files its games under."""

    local: date
    espn: tuple[date, ...]


@dataclass(frozen=True)
class _League:
    """One league's polling of one local day: when to try next, and the last good games."""

    day: _Day
    retry_at: float = 0.0  # monotonic
    failures: int = 0
    events: tuple[Event, ...] | None = None
    fetched: float = 0.0  # monotonic


def _local_day(now: datetime, zone: tzinfo) -> _Day:
    local = now.astimezone(zone).date()
    start = datetime.combine(local, time(), zone)
    end = datetime.combine(local + timedelta(days=1), time(), zone)
    first = start.astimezone(ESPN_ZONE).date()
    last = (end.astimezone(timezone.utc) - timedelta(microseconds=1)).astimezone(ESPN_ZONE).date()
    return _Day(local, tuple(first + timedelta(days=n) for n in range((last - first).days + 1)))


class TodayScores:
    def __init__(self, fetch: DayFetch, clock: Clock, zone: Callable[[], tzinfo],
                 wanted: Callable[[], frozenset[str]]) -> None:
        self._fetch = fetch
        self._clock = clock
        self._zone = zone
        self._wanted = wanted
        self._leagues: dict[str, _League] = {}
        self._failing: set[str] = set()
        self._announced: dict[str, EntityData | None] = {}
        self._listeners: dict[int, Listener] = {}
        self._listener_ids = 0
        self._wake = asyncio.Event()

    def entity(self, entity_id: str) -> EntityData | None:
        """The team's game among today's; None until today has been fetched, and once that is too old."""
        parsed = parse_sports_id(entity_id)
        state = None if parsed is None else self._leagues.get(parsed[0])
        if state is None or state.events is None or state.day != self._today():
            return None
        if self._clock.monotonic() - state.fetched > STALE_S:
            return None
        zone = self._zone()
        events = tuple(e for e in state.events if e.start.astimezone(zone).date() == state.day.local)
        return team_tracker_entity(parsed[0], events, str(parsed[1]), ())

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` when a wanted team's game today changes or goes. Returns a function that removes it."""
        self._listener_ids += 1
        key = self._listener_ids
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    def wake(self) -> None:
        """Look again: the wanted teams or the zone may have changed."""
        self._wake.set()

    async def run(self) -> None:
        while True:
            await self._poll_due()
            self._announce()
            await self._pause()

    def _today(self) -> _Day:
        return _local_day(self._clock.now(), self._zone())

    def _wanted_leagues(self) -> frozenset[str]:
        return frozenset(parsed[0] for i in self._wanted() if (parsed := parse_sports_id(i)) is not None)

    def _due(self, league: str, today: _Day) -> float:
        state = self._leagues.get(league)
        return float("-inf") if state is None or state.day != today else state.retry_at

    async def _poll_due(self) -> None:
        while True:
            wanted, today = self._wanted_leagues(), self._today()
            self._leagues = {lg: s for lg, s in self._leagues.items() if lg in wanted}
            self._failing &= wanted
            now = self._clock.monotonic()
            due = next((lg for lg in sorted(wanted) if self._due(lg, today) <= now), None)
            if due is None:
                return
            await self._poll(due, today)

    async def _poll(self, league: str, day: _Day) -> None:
        state = self._leagues.get(league)
        if state is None or state.day != day:
            state = _League(day)
        try:
            events: tuple[Event, ...] = ()
            for espn_date in day.espn:
                events += parse_scoreboard(await self._fetch(league, espn_date))
        except (SportsFetchFailed, SportsParseError) as exc:
            if league not in self._failing:
                _LOGGER.warning("sports games for today poll failed (%s): %s", league, exc)
            self._failing.add(league)
            delay = min(RETRY_S * 2 ** state.failures, POLL_S)
            self._leagues[league] = replace(state, retry_at=self._clock.monotonic() + delay,
                                            failures=min(state.failures + 1, 16))
            return
        if league in self._failing:
            _LOGGER.info("sports games for today poll recovered (%s)", league)
            self._failing.discard(league)
        now = self._clock.monotonic()
        self._leagues[league] = _League(day, now + POLL_S, 0, events, now)

    def _announce(self) -> None:
        current = {i: self.entity(i) for i in sorted(self._wanted())}
        if current == self._announced:
            return
        self._announced = current
        for listener in tuple(self._listeners.values()):
            try:
                listener()
            except Exception:  # one broken listener must not stop the poller
                _LOGGER.exception("today's games listener failed")

    def _sleep_s(self) -> float | None:
        """Until the next poll, a snapshot going stale or local midnight; None with nothing wanted."""
        wanted, today, now = self._wanted_leagues(), self._today(), self._clock.monotonic()
        if not wanted:
            return None
        midnight = datetime.combine(today.local + timedelta(days=1), time(), self._zone())
        waits = [midnight.timestamp() - self._clock.now().timestamp()]
        waits += [s.fetched + STALE_S + STALE_EDGE_S - now for s in self._leagues.values() if s.events is not None]
        # A league already due (the day turned just now) is looked at again at once.
        due = [max(self._due(league, today) - now, 0.0) for league in wanted]
        return min(due + [w for w in waits if w > 0])

    async def _pause(self) -> None:
        seconds = self._sleep_s()
        waits = {asyncio.create_task(self._wake.wait())}
        if seconds is not None:
            waits.add(asyncio.create_task(self._clock.sleep(seconds)))
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waits:
                task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)
        self._wake.clear()


class _Scores(Protocol):
    def entity(self, entity_id: str) -> EntityData | None: ...
    def add_listener(self, listener: Listener) -> Callable[[], None]: ...


class DatedFirst:
    """What the briefing reads: today's games by date, and the live board's answer for a team while there are none.
    One source answers per team, so a game is never listed twice."""

    def __init__(self, dated: _Scores, live: _Scores) -> None:
        self._dated = dated
        self._live = live

    def entity(self, entity_id: str) -> EntityData | None:
        found = self._dated.entity(entity_id)
        return self._live.entity(entity_id) if found is None else found

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        removers = (self._dated.add_listener(listener), self._live.add_listener(listener))

        def remove() -> None:
            for remover in removers:
                remover()

        return remove

"""The built-in score entities (`sports.<league>_<team id>`): ESPN's scoreboard, polled only for the leagues an
enabled activity uses, one request per league however many teams in it are wanted.

Cadence, per league: every 20 s while a wanted team's game is live, every minute from 15 minutes before a wanted
team's scheduled start (a delayed start included), every 10 minutes otherwise. The poller sleeps until the next
thing that matters: a league's next poll, the 15-minute mark of a game, the end of a final's 30 minutes, or the moment
a snapshot goes stale; `wake()` makes it look again.

A snapshot is one league's parsed scoreboard. `entity()` builds a team's entity from it at read time, so the final
linger and staleness need no poll to take effect. The linger is tracked in this process only: a game seen going from
live to final (on any two good polls, a failed one between them or not) shows its final for 30 minutes, and a game that
was already final when the process or the league's interest began never does. A failed poll keeps the last snapshot;
once it is older than three of the poll intervals it was fetched at, the entity is gone. A failure streak logs once,
with a status or an exception type and never a URL.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from director.clock import Clock
from director.ha import EntityData
from director.rules import SportsTrigger
from director.sports.attributes import chosen_event, team_tracker_entity
from director.sports.fetch import ScoreboardFetch, SportsFetchFailed
from director.sports.ids import parse_sports_id
from director.sports.parse import Event, SportsParseError, parse_scoreboard

_LOGGER = logging.getLogger(__name__)

LIVE_S = 20.0
SOON_S = 60.0
IDLE_S = 600.0
SOON_LEAD = timedelta(minutes=15)
LINGER_S = 30 * 60.0
STALE_AFTER_POLLS = 3
STALE_EDGE_S = 0.001  # wake just after the staleness line, so the check on waking sees the snapshot as too old

Listener = Callable[[], None]


class _HasEntities(Protocol):
    enabled: bool
    entities: tuple[str, ...]


class _HasTrigger(Protocol):
    enabled: bool
    trigger: object


class _HasWants(Protocol):
    activities: Iterable[_HasEntities]
    rules: Iterable[_HasTrigger]


def wanted_sports(settings: _HasWants) -> frozenset[str]:
    """The built-in team entities something reads: those of enabled activities (their entity or their condition's)
    and of enabled rules with a sports trigger."""
    from_activities = (e for a in settings.activities if a.enabled for e in a.entities)
    from_rules = (r.trigger.team for r in settings.rules if r.enabled and isinstance(r.trigger, SportsTrigger))
    return frozenset(e for e in (*from_activities, *from_rules) if parse_sports_id(e) is not None)


@dataclass(frozen=True)
class _Board:
    """One league's scoreboard as last fetched, and the poll interval it was fetched at."""

    events: tuple[Event, ...]
    fetched: float  # monotonic
    interval: float

    def stale(self, now: float) -> bool:
        return now - self.fetched > STALE_AFTER_POLLS * self.interval


def _cadence(events: tuple[Event, ...], teams: Iterable[str], lingering: frozenset[str],
             now: datetime) -> tuple[float, datetime | None]:
    """The poll interval the wanted teams' games call for, and the next 15-minute mark still ahead of `now`."""
    games = [g for t in teams if (g := chosen_event(events, t, lingering)) is not None]
    marks = [g.start - SOON_LEAD for g in games if g.state == "pre"]
    ahead = min((m for m in marks if m > now), default=None)
    if any(g.state == "in" for g in games):
        return LIVE_S, ahead
    return (SOON_S if any(m <= now for m in marks) else IDLE_S), ahead


class SportsScores:
    def __init__(self, fetch: ScoreboardFetch, clock: Clock, wanted: Callable[[], frozenset[str]]) -> None:
        self._fetch = fetch
        self._clock = clock
        self._wanted = wanted
        self._boards: dict[str, _Board] = {}
        self._attempt: dict[str, float] = {}  # when each league was last tried, good or not (monotonic)
        self._failing: set[str] = set()
        self._final_seen: dict[tuple[str, str], float] = {}  # (league, event id) -> when it went live -> final
        self._announced: dict[str, EntityData | None] = {}
        self._listeners: dict[int, Listener] = {}
        self._listener_ids = 0
        self._wake = asyncio.Event()

    # ---- the entity -------------------------------------------------------------------------------

    def entity(self, entity_id: str) -> EntityData | None:
        """The team's game from its league's snapshot; None before the first poll, for an id that is not a team, and
        once the snapshot is too old to trust."""
        parsed = parse_sports_id(entity_id)
        board = None if parsed is None else self._boards.get(parsed[0])
        now = self._clock.monotonic()
        if parsed is None or board is None or board.stale(now):
            return None
        league, team = parsed
        return team_tracker_entity(league, board.events, str(team), self._lingering(league, now))

    def _lingering(self, league: str, now: float) -> frozenset[str]:
        return frozenset(event for (lg, event), seen in self._final_seen.items()
                         if lg == league and now - seen < LINGER_S)

    # ---- listeners and wake-ups -------------------------------------------------------------------

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` when a wanted team's entity changes, goes stale or stops lingering. Returns a remover."""
        self._listener_ids += 1
        key = self._listener_ids
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    def wake(self) -> None:
        """Look again now: the leagues activities want may have changed."""
        self._wake.set()

    def _announce(self) -> None:
        """Tell the listeners when what `entity()` answers for the wanted teams has changed since they last heard."""
        current = {i: self.entity(i) for i in sorted(self._wanted())}
        if current == self._announced:
            return
        self._announced = current
        for listener in tuple(self._listeners.values()):
            try:
                listener()
            except Exception:  # one broken listener must not stop the poller
                _LOGGER.exception("sports listener failed")

    # ---- polling ----------------------------------------------------------------------------------

    def _teams(self) -> Mapping[str, frozenset[str]]:
        """The wanted team ids of each league wanted."""
        by_league: dict[str, set[str]] = {}
        for entity_id in self._wanted():
            parsed = parse_sports_id(entity_id)
            if parsed is not None:
                by_league.setdefault(parsed[0], set()).add(str(parsed[1]))
        return {league: frozenset(teams) for league, teams in by_league.items()}

    async def run(self) -> None:
        while True:
            await self._poll_due()
            self._announce()
            await self._pause()

    def _forget_unwanted(self, wanted: Mapping[str, frozenset[str]]) -> None:
        for league in [lg for lg in {*self._boards, *self._attempt} if lg not in wanted]:
            self._boards.pop(league, None)
            self._attempt.pop(league, None)
            self._failing.discard(league)
        self._final_seen = {k: v for k, v in self._final_seen.items() if k[0] in wanted}

    async def _poll_due(self) -> None:
        """Poll every league that is due, looking again after each fetch: a league can fall due while another's
        fetch is in flight. Each poll records its attempt, so a league is never due again at once."""
        while True:
            wanted = self._teams()
            self._forget_unwanted(wanted)
            now = self._clock.monotonic()
            due = next((lg for lg in sorted(wanted) if self._due(lg, wanted[lg]) <= now), None)
            if due is None:
                break
            await self._poll(due)
        now = self._clock.monotonic()
        self._final_seen = {k: v for k, v in self._final_seen.items() if now - v < LINGER_S}

    def _interval(self, league: str, teams: frozenset[str]) -> tuple[float, float | None]:
        """The league's poll interval now, and the monotonic time of the next 15-minute mark ahead."""
        board = self._boards.get(league)
        if board is None:
            return SOON_S, None  # nothing fetched yet (the first try failed): try again soon
        mono, wall = self._clock.monotonic(), self._clock.now()
        interval, ahead = _cadence(board.events, teams, self._lingering(league, mono), wall)
        return interval, None if ahead is None else mono + (ahead - wall).total_seconds()

    def _due(self, league: str, teams: frozenset[str]) -> float:
        """When the league is next polled: now when it never was, else its interval after the last try, sooner when a
        game's 15-minute mark falls before that."""
        attempt = self._attempt.get(league)
        if attempt is None:
            return float("-inf")
        interval, mark = self._interval(league, teams)
        return attempt + interval if mark is None else min(attempt + interval, mark)

    async def _poll(self, league: str) -> None:
        try:
            events = parse_scoreboard(await self._fetch(league))
        except (SportsFetchFailed, SportsParseError) as exc:
            if league not in self._failing:
                _LOGGER.warning("sports scoreboard poll failed (%s): %s", league, exc)
            self._failing.add(league)
            self._attempt[league] = self._clock.monotonic()
            return
        teams = self._teams().get(league)
        if teams is None:  # nothing wants the league any more: these are not wanted numbers
            return
        if league in self._failing:
            _LOGGER.info("sports scoreboard poll recovered (%s)", league)
            self._failing.discard(league)
        now = self._clock.monotonic()
        self._note_finals(league, self._boards.get(league), events, now)
        interval, _ = _cadence(events, teams, self._lingering(league, now), self._clock.now())
        self._boards[league] = _Board(events, now, interval)
        self._attempt[league] = now

    def _note_finals(self, league: str, before: _Board | None, after: tuple[Event, ...], now: float) -> None:
        """Remember each game that went from live to final between the two snapshots, wanted or not."""
        if before is None:
            return
        live = {e.id for e in before.events if e.state == "in"}
        for event in after:
            if event.state == "post" and event.id in live:
                self._final_seen[(league, event.id)] = now

    async def _pause(self) -> None:
        """Sleep until the next thing that matters, or until woken."""
        wanted = self._teams()
        now = self._clock.monotonic()
        moments = [self._due(league, teams) for league, teams in wanted.items()]
        moments += [b.fetched + STALE_AFTER_POLLS * b.interval + STALE_EDGE_S
                    for league, b in self._boards.items() if league in wanted]
        moments += [seen + LINGER_S for (league, _), seen in self._final_seen.items() if league in wanted]
        woken = asyncio.create_task(self._wake.wait())
        waits = {woken}
        ahead = [m for m in moments if m > now]  # with nothing ahead (nothing wanted) only a wake ends the wait
        if ahead:
            waits.add(asyncio.create_task(self._clock.sleep(min(ahead) - now)))
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waits:
                task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)
        self._wake.clear()

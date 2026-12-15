"""The team list behind the editor's Team dropdown: ESPN's teams endpoint per league, fetched by the director and cached
for a day, so the browser never calls ESPN and a day of editing costs one request per league.

One fetch per league at a time (concurrent callers share it). A failed refresh serves the stale list; with nothing
cached it raises TeamsUnavailable. A failure is never cached.
"""

from __future__ import annotations

import asyncio
import logging

from director.clock import Clock
from director.sports.fetch import SportsFetchFailed, TeamsFetch
from director.sports.parse import SportsParseError, TeamEntry, parse_teams

_LOGGER = logging.getLogger(__name__)

TEAMS_TTL_S = 24 * 60 * 60.0

Teams = tuple[TeamEntry, ...]


class TeamsUnavailable(Exception):
    """ESPN's team list could not be had and none is cached."""


class TeamsDirectory:
    def __init__(self, fetch: TeamsFetch, clock: Clock) -> None:
        self._fetch = fetch
        self._clock = clock
        self._entries: dict[str, tuple[float, Teams]] = {}  # league -> (fetched at, teams), monotonic
        self._inflight: dict[str, asyncio.Task[Teams | None]] = {}

    async def teams(self, league: str) -> Teams:
        """The league's teams sorted by name. Raises TeamsUnavailable when there is no list to give."""
        entry = self._entries.get(league)
        if entry is not None and self._clock.monotonic() - entry[0] < TEAMS_TTL_S:
            return entry[1]
        task = self._inflight.get(league)
        if task is None:
            task = self._inflight[league] = asyncio.create_task(self._load(league))
        fresh = await asyncio.shield(task)  # a caller that goes away does not cancel the others' fetch
        if fresh is not None:
            return fresh
        if entry is not None:
            return entry[1]
        raise TeamsUnavailable(league)

    async def _load(self, league: str) -> Teams | None:
        """The fresh list (stored), or None after logging why not."""
        try:
            teams = parse_teams(await self._fetch(league))
            if not teams:
                raise SportsParseError("the body lists no teams")
        except (SportsFetchFailed, SportsParseError) as exc:
            _LOGGER.warning("sports teams fetch failed (%s): %s", league, exc)
            return None
        finally:
            self._inflight.pop(league, None)
        ordered = tuple(sorted(teams, key=lambda t: t.name.casefold()))
        self._entries[league] = (self._clock.monotonic(), ordered)
        return ordered

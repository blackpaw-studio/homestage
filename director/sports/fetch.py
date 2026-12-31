"""Outbound HTTP for the built-in scores: ESPN's public scoreboard and teams endpoints, one request per league (and
date).

A GET with a total timeout, no redirects and a body cap. A non-200 status, a transport error, a timeout or an oversize
body raises SportsFetchFailed; its message is a status or an exception type, never a URL or a body. The requests
carry the project's User-Agent and nothing about whoever runs it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date
from functools import partial

import aiohttp

from director.app_icons.fetch import FetchFailed
from director.http_get import USER_AGENT, Get, capped_get
from director.sports.ids import LEAGUE_PATHS

ACCEPT = "application/json"
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
FETCH_TIMEOUT_S = 10.0
SCOREBOARD_MAX_BYTES = 4 * 1024 * 1024  # a busy NFL Sunday is about 260 KB
TEAMS_MAX_BYTES = 2 * 1024 * 1024
TEAMS_PAGE_LIMIT = 100  # ESPN's biggest league has 32 teams

BodyFetch = Callable[[str], Awaitable[bytes]]  # (league) -> the 200 body
ScoreboardFetch = TeamsFetch = BodyFetch
DayFetch = Callable[[str, date], Awaitable[bytes]]  # (league, US Eastern date) -> the 200 body


class SportsFetchFailed(Exception):
    """The request did not produce a 200. The message never holds the body or a URL."""


def scoreboard_url(league: str, day: date | None = None) -> str:
    """Undated, ESPN picks the day: it stays on last night until later in the day."""
    query = "" if day is None else f"?dates={day:%Y%m%d}"
    return f"{ESPN}/{LEAGUE_PATHS[league]}/scoreboard{query}"


def teams_url(league: str) -> str:
    return f"{ESPN}/{LEAGUE_PATHS[league]}/teams?limit={TEAMS_PAGE_LIMIT}"


def sports_get(session: aiohttp.ClientSession, version: str, max_body: int,
               timeout_s: float = FETCH_TIMEOUT_S) -> Get:
    return capped_get(session, {"User-Agent": USER_AGENT.format(version=version), "Accept": ACCEPT},
                      max_body, timeout_s)


def _fetch(get: Get, url_for: Callable[[str], str]) -> BodyFetch:
    async def fetch(league: str) -> bytes:
        if league not in LEAGUE_PATHS:
            raise ValueError(f"unknown league {league!r}")
        try:
            reply = await get(url_for(league))
        except FetchFailed as exc:
            raise SportsFetchFailed(str(exc)) from None
        if reply.status != 200:
            raise SportsFetchFailed(f"HTTP {reply.status}")
        return reply.body

    return fetch


def scoreboard_fetch(get: Get) -> ScoreboardFetch:
    return _fetch(get, scoreboard_url)


def day_scoreboard_fetch(get: Get) -> DayFetch:
    async def fetch(league: str, day: date) -> bytes:
        return await _fetch(get, partial(scoreboard_url, day=day))(league)

    return fetch


def teams_fetch(get: Get) -> TeamsFetch:
    return _fetch(get, teams_url)

"""ESPN's scoreboard and teams JSON as immutable values. Pure: no I/O, no clock.

A top level that is not a scoreboard (or teams list) raises SportsParseError; a single event or team that does not
parse is skipped, so one odd game never hides the rest of the day. `Event` keeps exactly what Team Tracker's
`set_values.py` reads, so the entity builder (attributes.py) can reproduce its attributes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

State = Literal["pre", "in", "post"]
_STATES = ("pre", "in", "post")
_HEX6 = re.compile(r"^[0-9a-fA-F]{6}$")


class SportsParseError(Exception):
    """The body is not an ESPN scoreboard or teams list. The message never holds the body."""


@dataclass(frozen=True)
class Competitor:
    team_id: str
    home_away: str
    abbr: str
    name: str
    score: str
    colors: tuple[str, ...]  # `#rrggbb`: the team colour then the alternate, any that is not six hex digits dropped
    logo: str | None


@dataclass(frozen=True)
class Event:
    id: str
    start: datetime
    state: State
    period: int | None
    short_detail: str
    competitors: tuple[Competitor, ...]

    def competitor(self, team_id: str) -> Competitor | None:
        return next((c for c in self.competitors if c.team_id == team_id), None)


@dataclass(frozen=True)
class TeamEntry:
    id: str
    abbr: str
    name: str
    logo: str | None


def _object(body: bytes) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError):
        raise SportsParseError("the body is not JSON") from None
    if not isinstance(doc, dict):
        raise SportsParseError("the body is not a JSON object")
    return doc


def _text(raw: object) -> str | None:
    return raw if isinstance(raw, str) and raw else None


def _id(raw: object) -> str | None:
    return str(raw) if isinstance(raw, (str, int)) and not isinstance(raw, bool) and str(raw) else None


def _logo(team: dict[str, Any]) -> str | None:
    logo = _text(team.get("logo"))
    if logo is not None:
        return logo
    logos = team.get("logos")
    first = logos[0] if isinstance(logos, list) and logos else None
    return _text(first.get("href")) if isinstance(first, dict) else None


def _colors(team: dict[str, Any]) -> tuple[str, ...]:
    return tuple(f"#{c}" for c in (team.get("color"), team.get("alternateColor"))
                 if isinstance(c, str) and _HEX6.match(c))


def _start(raw: object) -> datetime:
    if not isinstance(raw, str):
        raise ValueError("no start time")
    start = datetime.fromisoformat(raw)
    return start.replace(tzinfo=timezone.utc) if start.tzinfo is None else start


def _score(raw: object) -> str:
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise ValueError("no score")
    return str(raw)


def _competitor(raw: dict[str, Any]) -> Competitor:
    team = raw["team"]
    team_id, abbr = _id(team.get("id")), _text(team.get("abbreviation"))
    home_away = raw.get("homeAway")
    if team_id is None or abbr is None or home_away not in ("home", "away"):
        raise ValueError("incomplete competitor")
    return Competitor(team_id, home_away, abbr, _text(team.get("displayName")) or abbr, _score(raw.get("score", "0")),
                      _colors(team), _logo(team))


def _event(raw: dict[str, Any]) -> Event:
    competition = raw["competitions"][0]
    status = competition.get("status") or raw["status"]  # Team Tracker prefers the competition's, so do we
    kind = status["type"]
    state, event_id = kind["state"], _id(raw.get("id"))
    if state not in _STATES or event_id is None:
        raise ValueError("unknown state or id")
    period = status.get("period")
    competitors = tuple(_competitor(c) for c in competition["competitors"])
    if len(competitors) != 2:
        raise ValueError("not a two-team game")
    return Event(event_id, _start(raw.get("date") or competition.get("date")), state,
                 period if type(period) is int else None, _text(kind.get("shortDetail")) or "", competitors)


def parse_scoreboard(body: bytes) -> tuple[Event, ...]:
    raw = _object(body).get("events")
    if not isinstance(raw, list):
        raise SportsParseError("the scoreboard has no events list")
    events = []
    for item in raw:
        try:
            events.append(_event(item))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            continue
    return tuple(events)


def _team(raw: dict[str, Any]) -> TeamEntry | None:
    team = raw["team"]
    team_id, name = _id(team.get("id")), _text(team.get("displayName"))
    if team_id is None or name is None or team.get("isActive") is False:
        return None
    return TeamEntry(team_id, _text(team.get("abbreviation")) or name, name, _logo(team))


def parse_teams(body: bytes) -> tuple[TeamEntry, ...]:
    try:
        raw = _object(body)["sports"][0]["leagues"][0]["teams"]
    except (KeyError, IndexError, TypeError):
        raise SportsParseError("the body has no teams list") from None
    if not isinstance(raw, list):
        raise SportsParseError("the body has no teams list")
    teams = []
    for item in raw:
        try:
            team = _team(item)
        except (KeyError, TypeError, AttributeError):
            continue
        if team is not None:
            teams.append(team)
    return tuple(teams)

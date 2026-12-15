"""One team's `EntityData` from a league's scoreboard, in Team Tracker's shape, so the scorebug cannot tell the
built-in source from the Home Assistant integration.

The tracked team is always `team_*` and the other `opponent_*`; the renderer draws `team_*` left and `opponent_*`
right whatever the home/away, so the two are never swapped by it. `quarter` is the status period and `clock` the status
`shortDetail`, as Team Tracker sets them (vasqued2/ha-teamtracker, set_values.py).
"""

from __future__ import annotations

from collections.abc import Collection
from types import MappingProxyType
from typing import Any

from director.ha import EntityData
from director.sports.parse import Competitor, Event

STATES = {"pre": "PRE", "in": "IN", "post": "POST"}
NOT_FOUND = "NOT_FOUND"


def chosen_event(events: Collection[Event], team_id: str, lingering: Collection[str]) -> Event | None:
    """The game a team shows: the live one, else a final still lingering, else the next to start, else the latest
    final; None when the team has no game on the board. One scoreboard can hold a doubleheader."""
    games = [e for e in events if e.competitor(team_id) is not None]
    if not games:
        return None
    for wanted in (lambda e: e.state == "in", lambda e: e.state == "post" and e.id in lingering):
        found = [e for e in games if wanted(e)]
        if found:
            return max(found, key=lambda e: e.start)
    upcoming = [e for e in games if e.state == "pre"]
    return min(upcoming, key=lambda e: e.start) if upcoming else max(games, key=lambda e: e.start)


def _side(prefix: str, c: Competitor) -> dict[str, Any]:
    return {f"{prefix}_id": c.team_id, f"{prefix}_name": c.name, f"{prefix}_abbr": c.abbr,
            f"{prefix}_score": c.score, f"{prefix}_homeaway": c.home_away, f"{prefix}_colors": list(c.colors),
            f"{prefix}_logo": c.logo}


def team_tracker_entity(league: str, events: Collection[Event], team_id: str,
                        lingering: Collection[str]) -> EntityData:
    """The entity for `team_id` among `events` (one league's scoreboard). `lingering` holds the ids of finals still
    inside their 30 minutes. A team with no game on the board is NOT_FOUND: not an error, just nothing to show."""
    event = chosen_event(events, team_id, lingering)
    if event is None:
        return EntityData(NOT_FOUND, MappingProxyType({"league": league, "team_id": team_id, "show_final": False}))
    mine = event.competitor(team_id)
    other = next(c for c in event.competitors if c is not mine)
    attributes = {"league": league, **_side("team", mine), **_side("opponent", other), "quarter": event.period,
                  "clock": event.short_detail, "date": event.start.isoformat(), "show_final": event.id in lingering}
    return EntityData(STATES[event.state], MappingProxyType(attributes))

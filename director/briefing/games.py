"""Tonight's games: those of the teams an enabled score activity already follows that start later today."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, tzinfo
from typing import Any

from director.briefing.model import Game
from director.ha import EntityData
from director.settings import EffectiveSettings
from director.sports.ids import parse_sports_id

UPCOMING = "PRE"

Entity = Callable[[str], EntityData | None]


def _title(game: Mapping[str, Any]) -> str:
    team, opponent = game["team_name"], game["opponent_name"]
    if game["team_homeaway"] == "home":
        return f"{opponent} at {team}"
    return f"{team} {'at' if game['team_homeaway'] == 'away' else 'vs'} {opponent}"


def followed_teams(settings: EffectiveSettings) -> tuple[str, ...]:
    """The built-in teams of enabled score activities: there is no separate team list."""
    return tuple(a.entity for a in settings.activities
                 if a.enabled and a.template.type == "score" and parse_sports_id(a.entity) is not None)


def games_today(settings: EffectiveSettings, sports: Entity, now: datetime, zone: tzinfo) -> tuple[Game, ...]:
    """Soonest first; a game between two followed teams appears once."""
    today = now.astimezone(zone).date()
    found: dict[tuple, Game] = {}
    for team in followed_teams(settings):
        entity = sports(team)
        if entity is None or entity.state != UPCOMING:
            continue
        game = entity.attributes
        start = datetime.fromisoformat(game["date"]).astimezone(zone)
        if start.timestamp() <= now.timestamp() or start.date() != today:
            continue
        key = (game["league"], frozenset((game["team_id"], game["opponent_id"])), start.timestamp())
        found.setdefault(key, Game(_title(game), start))
    return tuple(sorted(found.values(), key=lambda g: g.start.timestamp()))
